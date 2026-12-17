"""Private, ephemeral trace shared by one MCP business child and its host."""

import errno
import hashlib
import json
import os
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock
from typing import Any
from uuid import uuid4

from payout_detective.adapters.contracts import parse_json
from payout_detective.application.admission import (
    INTERNAL,
    check_result,
    checked_argument,
)
from payout_detective.domain.model import (
    CallRecord,
    CaseScope,
    LookupResult,
    ProviderPaymentId,
    RunId,
)


class TraceError(ValueError):
    """The trace cannot be trusted. Never include its paths or contents."""


class TraceWriteError(SystemExit):
    """A child that cannot record a business call must terminate nonzero."""


def _scope_digest(scope: CaseScope) -> bytes:
    return hashlib.sha256(scope.model_dump_json().encode()).digest()


def _write_new(path: Path, data: bytes) -> None:
    fd = os.open(
        path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600
    )
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _read_error(error: Exception) -> str:
    if isinstance(error, ValueError):
        return "invalid_result"
    if isinstance(error, OSError):
        if error.errno == errno.EACCES:
            return "EACCES"
        if error.errno == errno.ENOENT:
            return "ENOENT"
    return "read_failed"


class TraceWriter:
    """Discovery is stateless. Claim the directory only on the first business call."""

    def __init__(self, scope: CaseScope, trace_dir: Path):
        self._scope = scope
        self._directory = trace_dir
        self._lock = RLock()
        self._sequence = 0
        self._seen: set[str] = set()
        self._child = uuid4().hex
        self._pid = os.getpid()
        self._failed = False
        self._mapped: ProviderPaymentId | None = None

    @property
    def provider_payment_id(self) -> ProviderPaymentId | None:
        return self._mapped

    def _claim(self) -> None:
        directory = self._directory
        directory.mkdir(mode=0o700, exist_ok=True)
        if directory.is_symlink():
            raise TraceError()
        # A concurrent or restarted writer leaves a second marker, permanently
        # invalidating the run even if the first child eventually completes.
        marker = directory / f"{self._child}.owner"
        _write_new(marker, _scope_digest(self._scope))
        if set(directory.iterdir()) != {marker}:
            raise TraceError()

    def _publish(self, record: CallRecord) -> None:
        final = self._directory / f"{record.sequence:06d}.json"
        temporary = final.with_suffix(".tmp")
        _write_new(temporary, record.model_dump_json().encode())
        os.replace(temporary, final)

    def _begin(self, tool: str, arguments: dict[str, Any]) -> CallRecord:
        if self._failed or os.getpid() != self._pid:
            raise TraceWriteError(1)
        # Leave the writer disabled if publication or the reader is interrupted.
        self._failed = True
        if self._sequence == 0:
            self._claim()
        self._sequence += 1
        pending = CallRecord(
            run_id=self._scope.run_id,
            scope_id=self._scope.scope_id,
            fixture_revision=self._scope.fixture_revision,
            call_id=f"{self._child}_{self._sequence}",
            sequence=self._sequence,
            tool=tool,
            arguments_json=json.dumps(
                arguments, separators=(",", ":"), allow_nan=False
            ),
            started_at=datetime.now(UTC),
            status="pending",
        )
        self._publish(pending)
        return pending

    def _finish(
        self,
        pending: CallRecord,
        *,
        result: LookupResult | None = None,
        error: str | None = None,
    ) -> None:
        try:
            self._publish(
                pending.model_copy(
                    update={
                        "status": "ok" if result is not None else "error",
                        "result": result,
                        "error_code": error,
                        "retrieved_at": datetime.now(UTC),
                    }
                )
            )
        except Exception:
            raise TraceWriteError(1) from None
        self._failed = False

    def execute(
        self, tool: str, arguments: dict[str, Any], read: Callable[[], LookupResult]
    ) -> LookupResult:
        with self._lock:
            try:
                pending = self._begin(tool, arguments)
            except Exception:
                raise TraceWriteError(1) from None

            code = "invalid_arguments"
            try:
                if tool in self._seen or (tool == INTERNAL and pending.sequence != 1):
                    raise ValueError("unexpected lookup")
                self._seen.add(tool)
                argument = checked_argument(self._scope, pending, self._mapped)
                code = "read_failed"
                result = read()
                code = "invalid_result"
                if not isinstance(result, LookupResult):
                    raise ValueError("invalid result")
                # Validate even copied models before exposing their contents to MCP.
                result = LookupResult.model_validate(result.model_dump())
                check_result(self._scope, tool, argument, result)
            except Exception as exc:
                if code == "read_failed":
                    code = _read_error(exc)
                self._finish(pending, error=code)
                raise

            self._finish(pending, result=result)
            if tool == INTERNAL and result.outcome == "ok":
                self._mapped = result.records[0].provider_payment_id
            return result


class FileEvidenceTrace:
    """The coordinator calls seal after child shutdown. Never consult live readers."""

    def __init__(self, scope: CaseScope, trace_dir: Path):
        self._scope = scope
        self._directory = trace_dir
        self._sealed: tuple[CallRecord, ...] | None = None

    def seal(self, run_id: RunId) -> tuple[CallRecord, ...]:
        if run_id != self._scope.run_id:
            raise TraceError("wrong_run")
        if self._sealed is None:
            try:
                self._sealed = self._snapshot()
            except (OSError, ValueError, RecursionError):
                raise TraceError("invalid_trace") from None
        return self._sealed

    def _snapshot(self) -> tuple[CallRecord, ...]:
        if self._directory.is_symlink():
            raise TraceError()
        entries = {p.name: p for p in self._directory.iterdir()}
        if not entries:
            return ()
        if any(path.is_symlink() or not path.is_file() for path in entries.values()):
            raise TraceError()
        (marker,) = (p for p in entries.values() if p.suffix == ".owner")
        if not re.fullmatch("[0-9a-f]{32}", marker.stem):
            raise TraceError()
        if marker.read_bytes() != _scope_digest(self._scope):
            raise TraceError()
        del entries[marker.name]
        calls = []
        while entries:
            sequence = len(calls) + 1
            final = f"{sequence:06d}.json"
            temporary = f"{sequence:06d}.tmp"
            # During final replacement the pending record remains authoritative.
            # Before the first replacement a complete pending temp is also usable.
            path = entries.get(final, entries.get(temporary))
            if path is None:
                raise TraceError()
            call = parse_json(CallRecord, path.read_bytes())
            if (
                call.call_id != f"{marker.stem}_{sequence}"
                or call.sequence != sequence
                or call.run_id != self._scope.run_id
                or call.scope_id != self._scope.scope_id
                or call.fixture_revision != self._scope.fixture_revision
                or (temporary in entries and call.status != "pending")
            ):
                raise TraceError()
            entries.pop(final, None)
            entries.pop(temporary, None)
            if call.status == "pending" and entries:
                raise TraceError()
            calls.append(call)
        return tuple(calls)
