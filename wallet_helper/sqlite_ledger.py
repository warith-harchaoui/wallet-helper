"""SQLite-backed ledger: one file, concurrency-safe, with a cross-process lease.

An interchangeable backend for :class:`wallet_helper.ledger.Ledger`. The default
keeps one JSON file per entry, which is great for a single process. This backend
keeps everything in one SQLite file with write-ahead logging, so many processes
or hosts can share one store and update it without clobbering each other's reuse
counters.

It also adds a lease table (``claim`` / ``submit`` / ``release``) used for
cross-process single-flight: while one caller computes a key, others see it as
pending and wait, so the same heavy call is not run twice at the same time.

``sqlite3`` ships with Python, so this stays dependency-light: the shared,
concurrency-safe store without running a database server.

Author
------
Warith HARCHAOUI, https://linkedin.com/in/warith-harchaoui
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from wallet_helper.ledger import _DEFAULT_DIR

logger = logging.getLogger(__name__)


def _namespace_like(namespace: str) -> str:
    """Return a ``LIKE`` pattern matching only keys under ``namespace``.

    A namespace is normally a ``module.qualname`` and never contains a ``LIKE``
    metacharacter, but nothing stops a custom one from including ``%`` or ``_``.
    Left unescaped, ``stats("a%")`` or ``clear("a%")`` would match keys under an
    unrelated namespace that merely fits the pattern. The backslash is escaped
    first so escaping the other two characters cannot itself be undone; the
    trailing ``\\_%`` stays a real wildcard, matching any hash under it.
    """
    escaped = namespace.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
    return escaped + r"\_%"


class SqliteLedger:
    """A single-file SQLite store of results, with an in-flight lease table.

    Parameters
    ----------
    db_path : str or pathlib.Path, optional
        The database file. Defaults to ``<default ledger dir>/ledger.db`` (the
        same base as :class:`~wallet_helper.ledger.Ledger`, honouring
        ``$WALLET_HELPER_DIR``). Parent directories are created if missing.
    max_entries : int, optional
        A size cap. When set, each :meth:`put` also evicts down to the newest
        ``max_entries`` entries, so the store cannot grow without bound.

    Examples
    --------
    >>> import os_helper as osh
    >>> with osh.temporary_folder() as tmp:
    ...     lg = SqliteLedger(tmp + "/ledger.db")
    ...     lg.put("demo_x", {"ok": True})
    ...     lg.get("demo_x")
    {'ok': True}
    """

    def __init__(self, db_path: str | Path | None = None, max_entries: int | None = None) -> None:
        self.path = Path(db_path) if db_path is not None else _DEFAULT_DIR / "ledger.db"
        self.max_entries = max_entries
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._session() as conn:
            # WAL lets readers and one writer proceed at once, which is the point
            # of choosing SQLite over one-file-per-entry for shared use. It is an
            # optimisation, though, not a requirement -- see `_enable_wal`.
            self._enable_wal(conn)
            conn.execute(
                "CREATE TABLE IF NOT EXISTS entries ("
                "  key TEXT PRIMARY KEY,"
                "  result TEXT NOT NULL,"  # the result, stored as JSON
                "  created_at REAL NOT NULL,"
                "  expires_at REAL,"  # NULL means the entry never expires
                "  hits INTEGER NOT NULL DEFAULT 0"
                ")"
            )
            # One row per key while a leader computes it, so concurrent callers
            # wait instead of running the same work. `owner` is the fencing token
            # that guards extend/submit/release against a revived stale leader.
            conn.execute(
                # Lifetime tallies live in their own table precisely so that
                # DELETEs against `entries` -- eviction, expiry -- cannot take
                # them with them. SUM(hits) over surviving rows under-reports
                # the cache's value by everything it has tidied away.
                "CREATE TABLE IF NOT EXISTS counters (  name TEXT PRIMARY KEY,  value INTEGER NOT NULL DEFAULT 0)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS pending ("
                "  key TEXT PRIMARY KEY,"
                "  leased_at REAL NOT NULL,"
                "  owner TEXT NOT NULL DEFAULT ''"
                ")"
            )

    #: Backoff between attempts at the journal-mode change, in seconds. Fixed
    #: rather than random so a failure is reproducible: the whole point of this
    #: ladder is a race, and a race debugged against a random schedule is
    #: debugged twice.
    _WAL_BACKOFF: tuple[float, ...] = (0.02, 0.05, 0.12, 0.3)

    def _enable_wal(self, conn: sqlite3.Connection) -> str:
        """Put the database in WAL mode, without making the ledger depend on it.

        Returns the journal mode actually in force.

        The defect this exists for
        --------------------------
        Going into WAL needs exclusive access to the database file, and SQLite
        answers a journal-mode change with ``SQLITE_BUSY`` **without consulting
        the busy handler**. So the 30-second timeout that :meth:`_connect` sets
        -- the one whose docstring says "the timeout makes writers wait, not
        fail" -- is true of every other statement and false of this one.

        Three processes opening a cold ledger in the same instant is exactly
        that case, and it is the case this library exists to serve: the
        cross-process single-flight. Measured in ``sprezzature-accessibility``,
        whose test about three callers sharing one model call died with
        ``sqlite3.OperationalError: database is locked`` on this very line in
        roughly one run out of three. The ledger meant to stop three processes
        from duplicating work was the reason one of them crashed.

        What this does instead
        ----------------------
        **Read before writing.** ``PRAGMA journal_mode`` as a query costs
        nothing and takes no lock, and the mode is persistent in the file --
        so after the first process has set it, every later one reads ``wal``
        and never attempts the change at all. That alone removes the race from
        all but the first arrival.

        **Then retry, re-reading each time.** A loser of the race re-reads the
        mode between attempts, because the winner may have set it in the
        meantime; finding ``wal`` is success, not a retry worth making.

        **Then give up, and open anyway.** If the mode will not take, the
        ledger keeps the default rollback journal. Every statement still works
        and concurrent readers merely serialise against a writer. Refusing to
        open a cache over the journal mode is the worse failure by a wide
        margin -- it is the failure that was happening.
        """
        mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
        if mode == "wal":
            return mode
        for pause in self._WAL_BACKOFF:
            try:
                row = conn.execute("PRAGMA journal_mode=WAL").fetchone()
            except sqlite3.OperationalError:
                time.sleep(pause)
                mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
                if mode == "wal":
                    return mode
                continue
            mode = str(row[0]).lower() if row else mode
            if mode == "wal":
                return mode
            time.sleep(pause)
        # Not WAL, and that is survivable. Recorded on the instance rather than
        # raised or logged: a caller who cares can ask, and nothing about the
        # ledger's contract changes.
        self.journal_mode = mode
        return mode

    @property
    def location(self) -> str:
        """The database file that holds the entries (for display)."""
        return str(self.path)

    def _connect(self) -> sqlite3.Connection:
        """Open a connection; the timeout makes writers wait, not fail.

        The caller owns closing it. Used directly only by :meth:`claim`, which
        needs manual transaction control; every other method goes through
        :meth:`_session`.
        """
        return sqlite3.connect(self.path, timeout=30.0)

    @contextmanager
    def _session(self) -> Iterator[sqlite3.Connection]:
        """A short-lived connection: commit on success, roll back on error, always close.

        ``sqlite3.Connection`` used as its own context manager commits or rolls
        back but never closes, which would leak a connection (and a file
        descriptor) on every call. This wraps that behaviour and closes it too.
        """
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def has(self, key: str) -> bool:
        """Return ``True`` if a result is already stored for ``key``."""
        with self._session() as conn:
            row = conn.execute("SELECT 1 FROM entries WHERE key = ?", (key,)).fetchone()
        return row is not None

    def get_record(self, key: str) -> dict | None:
        """Return the full stored record, or ``None`` if absent."""
        with self._session() as conn:
            row = conn.execute(
                "SELECT key, result, created_at, expires_at, hits FROM entries WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return None
        return {"key": row[0], "result": json.loads(row[1]), "created_at": row[2], "expires_at": row[3], "hits": row[4]}

    def get(self, key: str) -> Any | None:
        """Return just the stored result for ``key``, or ``None`` if absent."""
        record = self.get_record(key)
        return None if record is None else record["result"]

    def put(self, key: str, result: Any, *, ttl: float | None = None, created_at: float | None = None) -> None:
        """Store ``result`` for ``key`` (overwrites, resetting the hit counter).

        With ``ttl`` set, the entry expires that many seconds after ``created_at``
        (default: now) and is then treated as a miss on the next :meth:`claim`
        and removed by :meth:`evict`. Set ``created_at`` to record a call made
        earlier, so its window runs from when it really happened.
        """
        now = time.time() if created_at is None else float(created_at)
        expires_at = now + ttl if ttl is not None else None
        with self._session() as conn:
            conn.execute(
                "INSERT INTO entries (key, result, created_at, expires_at, hits) VALUES (?, ?, ?, ?, 0) "
                "ON CONFLICT(key) DO UPDATE SET result=excluded.result, created_at=excluded.created_at, "
                "expires_at=excluded.expires_at, hits=0",
                (key, json.dumps(result, ensure_ascii=False), now, expires_at),
            )
        if self.max_entries is not None:
            self.evict(max_entries=self.max_entries)

    def register_hit(self, key: str) -> None:
        """Atomically count one reuse of ``key`` (no-op if absent).

        The ``hits = hits + 1`` runs as a single statement, so concurrent reuses
        never lose a count. This is the reason to prefer this backend over the
        read-modify-write of the JSON one under real concurrency.
        """
        with self._session() as conn:
            conn.execute("UPDATE entries SET hits = hits + 1 WHERE key = ?", (key,))
            self._bump(conn, "hits")

    def register_miss(self, key: str | None = None) -> None:
        """Count one call that had to be computed because the cache had nothing.

        Store-wide, because a miss has no entry to be counted against. Pairs
        with the lifetime hit tally so a caller can compute a hit rate, which
        is the number that answers "is this cache earning its keep" -- a raw
        hit count cannot.
        """
        with self._session() as conn:
            self._bump(conn, "misses")

    @staticmethod
    def _bump(conn, name: str, n: int = 1) -> None:
        """Add ``n`` to a lifetime counter, in one statement."""
        conn.execute(
            "INSERT INTO counters(name, value) VALUES(?, ?) ON CONFLICT(name) DO UPDATE SET value = value + ?",
            (name, n, n),
        )

    def stats(self, namespace: str | None = None) -> dict:
        """Count stored entries and their reuses, for the store or one namespace."""
        with self._session() as conn:
            if namespace is None:
                row = conn.execute("SELECT COUNT(*), COALESCE(SUM(hits), 0) FROM entries").fetchone()
            else:
                like = (_namespace_like(namespace),)
                row = conn.execute(
                    r"SELECT COUNT(*), COALESCE(SUM(hits), 0) FROM entries WHERE key LIKE ? ESCAPE '\'", like
                ).fetchone()
            counters = dict(conn.execute("SELECT name, value FROM counters").fetchall())
        # `entries`/`hits` describe what exists now; the lifetime tallies
        # describe everything this store has ever done and survive eviction.
        # They are always store-wide -- not attached to entries, so there is
        # nothing to filter them by.
        return {
            "entries": row[0],
            "hits": row[1],
            "lifetime_hits": int(counters.get("hits", 0)),
            "lifetime_misses": int(counters.get("misses", 0)),
        }

    def clear(self, namespace: str | None = None) -> None:
        """Delete entries, all or just one ``namespace`` (irreversible).

        The database file itself remains; only rows are removed.
        """
        with self._session() as conn:
            if namespace is None:
                conn.execute("DELETE FROM entries")
                conn.execute("DELETE FROM pending")
            else:
                like = (_namespace_like(namespace),)
                conn.execute(r"DELETE FROM entries WHERE key LIKE ? ESCAPE '\'", like)
                conn.execute(r"DELETE FROM pending WHERE key LIKE ? ESCAPE '\'", like)

    # --- Cross-process single-flight (claim / submit / release) ---------------
    # One leader computes a key while others wait, so the same heavy call is not
    # run twice at once across processes or hosts sharing this file.

    def claim(self, key: str, lease_seconds: float = 300.0) -> dict:
        """Get the cached result, or lease the right to compute it.

        Parameters
        ----------
        key : str
            The ledger key (see :func:`wallet_helper.ledger.make_key`).
        lease_seconds : float, optional
            How long a lease is honoured before it counts as abandoned, so a
            crashed leader cannot block waiters forever. Defaults to 300 s.

        Returns
        -------
        dict
            ``{"status": "hit", "result": ...}`` if it is already computed,
            ``{"status": "leased", "token": ...}`` if you are the leader (compute,
            then :meth:`submit` with the token), or ``{"status": "pending"}`` if
            another caller is computing it (wait and claim again).
        """
        conn = self._connect()
        conn.isolation_level = None  # take explicit control of the transaction
        try:
            # BEGIN IMMEDIATE grabs the write lock now, so the check-then-lease
            # below cannot race another process doing the same.
            conn.execute("BEGIN IMMEDIATE")
            now = time.time()
            row = conn.execute("SELECT result, expires_at FROM entries WHERE key = ?", (key,)).fetchone()
            if row is not None and (row[1] is None or now < row[1]):
                # A fresh entry: reuse it. An expired one falls through to re-lease.
                conn.execute("UPDATE entries SET hits = hits + 1 WHERE key = ?", (key,))
                conn.execute("COMMIT")
                return {"status": "hit", "result": json.loads(row[0])}
            lease = conn.execute("SELECT leased_at FROM pending WHERE key = ?", (key,)).fetchone()
            if lease is not None and (now - lease[0]) < lease_seconds:
                conn.execute("COMMIT")
                return {"status": "pending"}
            # No fresh entry and no live lease: grant one (stealing a stale lease)
            # with a fresh fencing token that the leader must present to finish.
            token = uuid.uuid4().hex
            conn.execute(
                "INSERT INTO pending (key, leased_at, owner) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET leased_at = excluded.leased_at, owner = excluded.owner",
                (key, now, token),
            )
            conn.execute("COMMIT")
            return {"status": "leased", "token": token}
        finally:
            conn.close()

    def submit(self, key: str, result: Any, *, token: str | None = None, ttl: float | None = None) -> dict | None:
        """Store a leader's result and release its own lease; return the record.

        The result is stored unconditionally (it is deterministic, so a late
        submit is harmless), but only a lease held by ``token`` is released, so a
        revived stale leader cannot drop a new leader's lease. Passing ``token``
        fences the release: duplicates coalesce as long as a leader finishes
        within its lease or keeps a heartbeat (a leader that silently overruns its
        lease can still be run twice, as with any time-based lease).
        """
        self.put(key, result, ttl=ttl)
        with self._session() as conn:
            if token is None:
                conn.execute("DELETE FROM pending WHERE key = ?", (key,))
            else:
                conn.execute("DELETE FROM pending WHERE key = ? AND owner = ?", (key, token))
        return self.get_record(key)

    def release(self, key: str, token: str | None = None) -> None:
        """Drop a lease so a waiter can take over (only your own, if ``token`` is given)."""
        with self._session() as conn:
            if token is None:
                conn.execute("DELETE FROM pending WHERE key = ?", (key,))
            else:
                conn.execute("DELETE FROM pending WHERE key = ? AND owner = ?", (key, token))

    def extend(self, key: str, token: str | None = None) -> bool:
        """Renew a lease so a long job is not treated as abandoned.

        A leader running longer than ``lease_seconds`` calls this (directly or
        through :meth:`heartbeat`) to reset the lease clock. With ``token`` the
        renewal only applies to a lease you still own, so a revived stale leader
        cannot extend the lease a new leader now holds.

        Returns
        -------
        bool
            ``True`` if a lease you may renew existed and was renewed.
        """
        with self._session() as conn:
            if token is None:
                cur = conn.execute("UPDATE pending SET leased_at = ? WHERE key = ?", (time.time(), key))
            else:
                cur = conn.execute(
                    "UPDATE pending SET leased_at = ? WHERE key = ? AND owner = ?", (time.time(), key, token)
                )
        return cur.rowcount > 0

    @contextmanager
    def heartbeat(self, key: str, token: str | None = None, *, interval: float = 60.0) -> Iterator[None]:
        """Renew ``key``'s lease every ``interval`` seconds for the duration of a block.

        Pass the ``token`` from :meth:`claim` so the renewal is fenced to the
        lease you hold. Wrap a long computation in this so its lease never lapses:

        >>> import os_helper as osh
        >>> with osh.temporary_folder() as tmp:
        ...     lg = SqliteLedger(tmp + "/ledger.db")
        ...     lease = lg.claim("job_1")
        ...     with lg.heartbeat("job_1", lease["token"], interval=0.05):
        ...         result = 6 * 7            # a long job, kept alive meanwhile
        ...     _ = lg.submit("job_1", result, token=lease["token"])
        ...     lg.get("job_1")
        42
        """
        stop = threading.Event()

        def _renew() -> None:
            # Ping until the block exits; wait() returns True only when stopped.
            # A failed renewal (say ``database is locked`` past the busy
            # timeout) is one missed beat, not the end of the heartbeat: left
            # to escape, it killed this thread while the block ran on,
            # believing its lease kept alive, until a waiter stole it.
            while not stop.wait(interval):
                try:
                    self.extend(key, token)
                except Exception as exc:
                    logger.warning(f"heartbeat for {key} missed a renewal: {exc}")

        thread = threading.Thread(target=_renew, daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(timeout=interval)

    def evict(self, *, max_entries: int | None = None, older_than: float | None = None) -> int:
        """Prune entries and return how many were removed.

        Expired entries are always removed. With ``older_than``, entries created
        more than that many seconds ago go too. With ``max_entries``, only the
        newest ``max_entries`` by creation time are kept.
        """
        now = time.time()
        with self._session() as conn:
            before = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
            conn.execute("DELETE FROM entries WHERE expires_at IS NOT NULL AND expires_at <= ?", (now,))
            if older_than is not None:
                conn.execute("DELETE FROM entries WHERE created_at < ?", (now - older_than,))
            if max_entries is not None:
                # Keep the newest max_entries; delete anything ranked below them.
                conn.execute(
                    "DELETE FROM entries WHERE key NOT IN (  SELECT key FROM entries ORDER BY created_at DESC LIMIT ?)",
                    (max_entries,),
                )
            after = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
        return before - after
