"""A durable local mailbox. Deliveries and receipts are stored in plaintext.

Use an application-owned directory with restricted access. The database is the
final recipient. Its receipts do not certify delivery to any external service.
"""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import TypeVar
from uuid import uuid4

from ..audit import Receipt
from ..core import Readers
from ..gateway import Delivery
from ._errors import AdapterError

_T = TypeVar("_T")
_APP_ID = 0x41494643  # AIFC
_SCHEMA = """CREATE TABLE deliveries (
    seq INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    route TEXT NOT NULL,
    audience TEXT NOT NULL,
    body TEXT NOT NULL,
    receipt_id TEXT NOT NULL UNIQUE,
    UNIQUE (run_id, operation_id)
)"""
_INSERT = """INSERT INTO deliveries
    (run_id, operation_id, attempt_id, route, audience, body, receipt_id)
    VALUES (?, ?, ?, ?, ?, ?, ?)"""


def _encode(audience: Readers) -> str:
    if audience.is_empty:
        raise ValueError("empty audience")
    return json.dumps(None if audience.is_all else sorted(audience.members), ensure_ascii=False)


def _decode(data: str) -> Readers:
    members = json.loads(data)
    if members is not None and not isinstance(members, list):
        raise ValueError("invalid audience")
    audience = Readers.all() if members is None else Readers.of(*members)
    if _encode(audience) != data:
        raise ValueError("invalid audience encoding")
    return audience


def _check(db: sqlite3.Connection) -> None:
    if db.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
        raise ValueError("invalid mailbox")


class _SQLiteStore:
    """Verified local storage. Each database format owns its exact set of tables."""

    _version: int
    _tables: tuple[str, ...]
    _recover_on_read = False

    def __init__(self, path: Path) -> None:
        if not isinstance(path, Path):
            raise TypeError("expected a pathlib.Path")
        self._path = path.absolute()
        try:
            handle = os.open(self._path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            created = False
        except OSError:
            raise AdapterError("cannot create mailbox") from None
        else:
            os.close(handle)
            created = True
        self._transaction(_check, create=created)

    def _transaction(
        self,
        action: Callable[[sqlite3.Connection], _T],
        *,
        write: bool = False,
        create: bool = False,
    ) -> _T:
        # A workflow may need SQLite to roll back a hot journal even for
        # the very first SELECT after a process dies. Never recreate a lost file.
        mode = "rw" if write or create or self._recover_on_read else "ro"
        uri = f"{self._path.as_uri()}?mode={mode}"
        try:
            with closing(sqlite3.connect(uri, uri=True, isolation_level=None, timeout=0)) as db, db:
                db.execute("PRAGMA trusted_schema = OFF")
                if write or create:
                    db.execute("PRAGMA synchronous = FULL")
                # The first immediate write can allocate page one. Inspect
                # the empty file before taking a write lock during creation.
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                if create and db.execute("PRAGMA page_count").fetchone() == (0,):
                    for statement in self._tables:
                        db.execute(statement)
                    db.execute(f"PRAGMA application_id = {_APP_ID}")
                    db.execute(f"PRAGMA user_version = {self._version}")
                # Check inside every transaction in case the file has been replaced.
                if (
                    db.execute("PRAGMA application_id").fetchone() != (_APP_ID,)
                    or db.execute("PRAGMA user_version").fetchone() != (self._version,)
                    or db.execute(
                        "SELECT sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY rowid"
                    ).fetchall() != [(sql,) for sql in self._tables]
                ):
                    raise ValueError("unrecognized mailbox")
                return action(db)
        except Exception:
            # Driver errors, malformed records and callback errors can contain private text.
            pass
        raise AdapterError("mailbox transaction failed")


class SQLiteReceiver(_SQLiteStore):
    """Create a new file or reopen a verified mailbox. No live handles are retained."""

    _version = 1
    _tables = (_SCHEMA,)

    def accept(self, effect: Delivery, permit: Callable[[], bool]) -> None:
        """Lock before checking uniqueness, then authorize immediately before writing."""
        if type(effect.text) is not str or not isinstance(effect.run_id, str) or not effect.run_id:
            raise ValueError("invalid delivery")
        receipt = Receipt(effect.operation_id, effect.attempt_id, effect.route, uuid4().hex)
        row = (
            effect.run_id,
            receipt.operation_id,
            receipt.attempt_id,
            receipt.route,
            _encode(effect.audience),
            effect.text,
            receipt.receipt_id,
        )

        def insert(db: sqlite3.Connection) -> bool:
            duplicate = db.execute(
                "SELECT 1 FROM deliveries WHERE run_id = ? AND operation_id = ?", row[:2]
            ).fetchone()
            if duplicate is not None:
                return False
            if permit() is True:
                db.execute(_INSERT, row)
            return True

        if not self._transaction(insert, write=True):
            raise ValueError("operation already received")

    def run_ids(self) -> tuple[str, ...]:
        """List runs with committed deliveries, in order of first acceptance."""

        def identifiers(db: sqlite3.Connection) -> tuple[str, ...]:
            rows = db.execute("SELECT run_id FROM deliveries GROUP BY run_id ORDER BY MIN(seq)")
            runs: list[str] = []
            for (run_id,) in rows:
                if type(run_id) is not str or not run_id:
                    raise ValueError("invalid run identifier")
                runs.append(run_id)
            return tuple(runs)

        return self._transaction(identifiers)

    def records(self, run_id: str) -> tuple[tuple[Delivery, Receipt], ...]:
        """Return one run in delivery order, including after process restart."""

        def read(db: sqlite3.Connection) -> tuple[tuple[Delivery, Receipt], ...]:
            records: list[tuple[Delivery, Receipt]] = []
            rows = db.execute(
                "SELECT operation_id, attempt_id, route, audience, body, receipt_id "
                "FROM deliveries WHERE run_id = ? ORDER BY seq",
                (run_id,),
            )
            for operation, attempt, route, audience, text, receipt_id in rows:
                if type(text) is not str:
                    raise ValueError("invalid mailbox body")
                receipt = Receipt(operation, attempt, route, receipt_id)
                delivery = Delivery(run_id, operation, attempt, route, _decode(audience), text)
                records.append((delivery, receipt))
            return tuple(records)

        return self._transaction(read)
