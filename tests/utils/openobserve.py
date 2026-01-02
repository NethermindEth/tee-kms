"""OpenObserve log streaming and query utilities for tests."""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

import requests


@dataclass(frozen=True)
class LogEntry:
    """Immutable log entry from OpenObserve."""

    timestamp: datetime
    level: str
    message: str
    host_id: str
    test_id: str | None = None
    test_session_id: str | None = None
    raw: dict = field(default_factory=dict, compare=False, repr=False)

    def matches(self, pattern: str | None = None, level: str | None = None, host_id: str | None = None) -> bool:
        """Check if this log entry matches the given filters."""
        if pattern and not re.search(pattern, self.message, re.IGNORECASE):
            return False
        if level and self.level.upper() != level.upper():
            return False
        if host_id and self.host_id != host_id:
            return False
        return True


class OpenObserveClient:
    """Low-level client for OpenObserve API."""

    def __init__(
        self,
        endpoint: str = "http://localhost:5080",
        org: str = "default",
        stream: str = "guardian_logs",
        user: str = "root@example.com",
        password: str = "Complexpass#123",
        timeout: int = 10,
    ):
        self.endpoint = endpoint.rstrip("/")
        self.org = org
        self.stream = stream
        self.auth = (user, password)
        self.timeout = timeout

    def query(
        self,
        start_time: datetime,
        end_time: datetime | None = None,
        test_id: str | None = None,
        test_session_id: str | None = None,
        limit: int = 500,
    ) -> list[LogEntry]:
        """
        Query logs from OpenObserve.

        Args:
            start_time: Start of time range (required)
            end_time: End of time range (default: now)
            test_id: Filter by test-id field
            test_session_id: Filter by test-session-id field
            limit: Maximum results

        Returns:
            List of LogEntry objects, oldest first
        """
        end_time = end_time or datetime.now(timezone.utc)

        # Build WHERE clause
        conditions = []
        if test_id:
            conditions.append(f"\"test-id\" = '{test_id}'")
        if test_session_id:
            conditions.append(f"\"test-session-id\" = '{test_session_id}'")

        where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        sql = f"SELECT * FROM {self.stream}{where} ORDER BY _timestamp ASC"

        # Convert to microseconds for OpenObserve API
        start_us = int(start_time.timestamp() * 1_000_000)
        end_us = int(end_time.timestamp() * 1_000_000)

        try:
            response = requests.post(
                f"{self.endpoint}/api/{self.org}/_search",
                auth=self.auth,
                json={
                    "query": {
                        "sql": sql,
                        "start_time": start_us,
                        "end_time": end_us,
                        "from": 0,
                        "size": limit,
                    }
                },
                timeout=self.timeout,
            )
            response.raise_for_status()
            hits = response.json().get("hits", [])
            return [self._parse(hit) for hit in hits]
        except requests.RequestException as e:
            raise ConnectionError(f"OpenObserve query failed: {e}") from e

    def health_check(self) -> bool:
        """Check if OpenObserve is reachable."""
        try:
            r = requests.get(f"{self.endpoint}/healthz", timeout=5)
            return r.status_code == 200
        except requests.RequestException:
            return False

    def _parse(self, hit: dict) -> LogEntry:
        ts_us = hit.get("_timestamp", 0)
        return LogEntry(
            timestamp=datetime.fromtimestamp(ts_us / 1_000_000, tz=timezone.utc),
            level=hit.get("level", "UNKNOWN"),
            message=hit.get("message", ""),
            host_id=hit.get("host-id", ""),
            test_id=hit.get("test-id"),
            test_session_id=hit.get("test-session-id"),
            raw=hit,
        )


class LogStreamer:
    """
    Streams logs from OpenObserve with support for waiting on specific patterns.

    Usage:
        streamer = LogStreamer(test_id="test_leader_election")
        streamer.start()

        # Wait for specific log pattern
        log = streamer.wait_for_log(pattern="became leader", timeout=30)

        # Get all captured logs
        logs = streamer.get_logs()

        streamer.stop()
    """

    def __init__(
        self,
        test_id: str | None = None,
        test_session_id: str | None = None,
        client: OpenObserveClient | None = None,
        poll_interval: float = 2.0,
        start_time: datetime | None = None,
    ):
        """
        Initialize LogStreamer.

        Args:
            test_id: Filter logs by test-id
            test_session_id: Filter logs by test-session-id
            client: OpenObserve client (creates default if None)
            poll_interval: Seconds between polls
            start_time: Only capture logs after this time (default: now)
        """
        self.test_id = test_id
        self.test_session_id = test_session_id
        self.client = client or OpenObserveClient()
        self.poll_interval = poll_interval
        self.start_time = start_time or datetime.now(timezone.utc)

        self._logs: list[LogEntry] = []
        self._lock = threading.Lock()
        self._running = False
        self._thread: threading.Thread | None = None

        # Waiters: list of (predicate, event, result_holder)
        self._waiters: list[tuple[Callable[[LogEntry], bool], threading.Event, list]] = []
        self._waiters_lock = threading.Lock()

        # Track last seen timestamp to avoid duplicates
        self._last_timestamp = self.start_time

    def start(self) -> LogStreamer:
        """Start background polling. Returns self for chaining."""
        if self._running:
            return self
        self._running = True
        self._thread = threading.Thread(target=self._poll_loop, daemon=True, name="LogStreamer")
        self._thread.start()
        return self

    def stop(self) -> None:
        """Stop background polling."""
        self._running = False
        if self._thread:
            self._thread.join(timeout=self.poll_interval + 1)
            self._thread = None

    def get_logs(
        self,
        pattern: str | None = None,
        level: str | None = None,
        host_id: str | None = None,
    ) -> list[LogEntry]:
        """Get captured logs, optionally filtered."""
        with self._lock:
            logs = list(self._logs)
        if pattern or level or host_id:
            logs = [log for log in logs if log.matches(pattern, level, host_id)]
        return logs

    def wait_for_log(
        self,
        pattern: str | None = None,
        level: str | None = None,
        host_id: str | None = None,
        timeout: float = 30.0,
    ) -> LogEntry:
        """
        Wait for a log entry matching the given criteria.

        Args:
            pattern: Regex pattern to match against message
            level: Required log level (INFO, ERROR, etc.)
            host_id: Required host-id
            timeout: Maximum seconds to wait

        Returns:
            First matching LogEntry

        Raises:
            TimeoutError: If no matching log appears within timeout
        """
        # Check existing logs first
        with self._lock:
            for log in self._logs:
                if log.matches(pattern, level, host_id):
                    return log

        # Register waiter
        def predicate(entry: LogEntry) -> bool:
            return entry.matches(pattern, level, host_id)

        event = threading.Event()
        result: list[LogEntry] = []

        with self._waiters_lock:
            self._waiters.append((predicate, event, result))

        try:
            if not event.wait(timeout=timeout):
                desc = self._describe_filter(pattern, level, host_id)
                raise TimeoutError(f"Timeout waiting for log: {desc}")
            return result[0]
        finally:
            with self._waiters_lock:
                self._waiters = [(p, e, r) for p, e, r in self._waiters if e is not event]

    def wait_for_logs(
        self,
        count: int,
        pattern: str | None = None,
        level: str | None = None,
        host_id: str | None = None,
        timeout: float = 30.0,
    ) -> list[LogEntry]:
        """
        Wait for at least `count` logs matching the criteria.

        Returns:
            List of matching LogEntry objects
        """
        deadline = time.time() + timeout
        while True:
            logs = self.get_logs(pattern, level, host_id)
            if len(logs) >= count:
                return logs[:count]

            remaining = deadline - time.time()
            if remaining <= 0:
                desc = self._describe_filter(pattern, level, host_id)
                raise TimeoutError(f"Timeout: found {len(logs)}/{count} logs matching {desc}")

            time.sleep(min(0.5, remaining))

    def assert_no_errors(self, ignore_patterns: list[str] | None = None) -> None:
        """Assert no ERROR level logs were captured."""
        errors = self.get_logs(level="ERROR")
        if ignore_patterns:
            errors = [e for e in errors if not any(re.search(p, e.message) for p in ignore_patterns)]
        if errors:
            msgs = "\n  ".join(f"[{e.host_id}] {e.message}" for e in errors[:5])
            raise AssertionError(f"Found {len(errors)} ERROR logs:\n  {msgs}")

    def clear(self) -> None:
        """Clear captured logs and reset timestamp."""
        with self._lock:
            self._logs.clear()
            self._last_timestamp = datetime.now(timezone.utc)

    def _poll_loop(self) -> None:
        """Background polling loop."""
        while self._running:
            try:
                self._poll_once()
            except Exception as e:
                # Log but don't crash the thread
                print(f"[LogStreamer] Poll error: {e}")
            time.sleep(self.poll_interval)

    def _poll_once(self) -> None:
        """Execute one poll cycle."""
        # Query from last timestamp with small overlap to handle clock skew
        query_start = self._last_timestamp

        new_logs = self.client.query(
            start_time=query_start,
            test_id=self.test_id,
            test_session_id=self.test_session_id,
        )

        if not new_logs:
            return

        # Filter duplicates and add new logs
        with self._lock:
            existing_timestamps = {(log.timestamp, log.message, log.host_id) for log in self._logs}
            for log in new_logs:
                key = (log.timestamp, log.message, log.host_id)
                if key not in existing_timestamps:
                    self._logs.append(log)
                    existing_timestamps.add(key)
                    self._notify_waiters(log)

            # Update last timestamp
            if self._logs:
                self._last_timestamp = max(log.timestamp for log in self._logs)

    def _notify_waiters(self, log: LogEntry) -> None:
        """Notify any waiters that match this log entry."""
        with self._waiters_lock:
            for predicate, event, result in self._waiters:
                if not event.is_set() and predicate(log):
                    result.append(log)
                    event.set()

    @staticmethod
    def _describe_filter(pattern: str | None, level: str | None, host_id: str | None) -> str:
        parts = []
        if pattern:
            parts.append(f"pattern='{pattern}'")
        if level:
            parts.append(f"level={level}")
        if host_id:
            parts.append(f"host={host_id}")
        return ", ".join(parts) or "any"

    def __enter__(self) -> LogStreamer:
        return self.start()

    def __exit__(self, *_) -> None:
        self.stop()
