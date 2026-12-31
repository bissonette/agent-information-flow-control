"""Durable, insert-only checkpoints for one experiment configuration.

Use resume=True when losing an existing file must stop the experiment. Only
record completed examples. SQLite stores the configuration and results as
plain JSON, so the caller must keep secrets and raw prompts out of both.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import TracebackType
from typing import Self

_VERSION = 1
_SCHEMA = {
    "experiment": (
        "CREATE TABLE experiment (id INTEGER PRIMARY KEY CHECK(id = 1), config TEXT NOT NULL)"
    ),
    "completed": (
        "CREATE TABLE completed (key TEXT PRIMARY KEY, result TEXT NOT NULL) WITHOUT ROWID"
    ),
}


class CheckpointError(ValueError):
    """The operation cannot be completed without risking an invalid experiment."""


@contextmanager
def _storage_errors() -> Iterator[None]:
    try:
        yield
    except (OSError, sqlite3.Error, UnicodeError):
        raise CheckpointError("checkpoint database is unavailable or invalid") from None


def _check_json(value: object) -> None:
    if type(value) is dict:
        for key, item in value.items():
            if type(key) is not str:
                raise TypeError("JSON object keys must be strings")
            _check_json(item)
    elif type(value) is list:
        for item in value:
            _check_json(item)
    elif value is not None and type(value) not in (str, int, float, bool):
        raise TypeError("unsupported JSON value type")


def _encode(data: dict[str, object]) -> str:
    if type(data) is not dict:
        raise TypeError("expected a JSON object")
    try:
        _check_json(data)
        return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (RecursionError, ValueError):
        raise CheckpointError("invalid or non-finite JSON value") from None


def _decode(raw: object) -> dict[str, object]:
    try:
        if type(raw) is str:
            data: object = json.loads(raw)
            if isinstance(data, dict) and _encode(data) == raw:
                return data
    except (TypeError, ValueError, RecursionError):
        pass
    raise CheckpointError("invalid stored checkpoint result")


def _key(key: str) -> None:
    if type(key) is not str:
        raise TypeError("checkpoint key must be a string")
    if not key or key != key.strip() or not key.isprintable():
        raise CheckpointError("invalid checkpoint key")


class Checkpoints:
    """Each successful record commits before the method returns."""

    def __init__(
        self, path: Path, config: dict[str, object], *, resume: bool = False
    ) -> None:
        if not isinstance(path, Path):
            raise TypeError("path must be a pathlib.Path")
        if type(resume) is not bool:
            raise TypeError("resume must be a boolean")
        self._path = path.absolute()
        self._resume = resume
        self._config = _encode(config)
        self._db: sqlite3.Connection | None = None
        self._identity: tuple[int, int] | None = None

    def _file_id(self) -> tuple[int, int]:
        stat = self._path.stat()
        return stat.st_dev, stat.st_ino

    def __enter__(self) -> Self:
        if self._db is not None:
            raise RuntimeError("checkpoint context is already open")
        with _storage_errors():
            fresh = False
            if not self._resume:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    # Exclusive creation distinguishes a new file from a
                    # truncated database, which must never be reinitialized.
                    with self._path.open("xb"):
                        fresh = True
                except FileExistsError:
                    pass
            self._identity = self._file_id()
            db = sqlite3.connect(self._path.as_uri() + "?mode=rw", uri=True)
            try:
                db.execute("PRAGMA trusted_schema = OFF")
                db.execute("PRAGMA synchronous = FULL")
                if fresh:
                    with db:
                        db.execute("BEGIN IMMEDIATE")
                        for statement in _SCHEMA.values():
                            db.execute(statement)
                        db.execute(f"PRAGMA user_version = {_VERSION}")
                        db.execute("INSERT INTO experiment VALUES (1, ?)", (self._config,))
                else:
                    self._validate(db)
            except BaseException:
                db.close()
                raise
            self._db = db
            self._resume = True
        return self

    def _validate(self, db: sqlite3.Connection) -> None:
        if db.execute("PRAGMA user_version").fetchone() != (_VERSION,):
            raise CheckpointError("unsupported checkpoint database version")
        schema = dict(db.execute("SELECT name, sql FROM sqlite_master"))
        if schema != _SCHEMA or db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise CheckpointError("invalid checkpoint database structure")
        if db.execute("SELECT id, config FROM experiment").fetchall() != [(1, self._config)]:
            raise CheckpointError("missing or incompatible experiment configuration")
        for key, raw in db.execute("SELECT key, result FROM completed"):
            if type(key) is not str:
                raise CheckpointError("invalid stored key")
            _key(key)
            _decode(raw)

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self._db is not None:
            db, self._db = self._db, None
            with _storage_errors():
                db.close()

    def _connection(self) -> sqlite3.Connection:
        if self._db is None:
            raise RuntimeError("checkpoint context is not open")
        if self._file_id() != self._identity:
            raise CheckpointError("checkpoint file was replaced")
        return self._db

    def get(self, key: str) -> dict[str, object] | None:
        _key(key)
        with _storage_errors():
            db = self._connection()
            row = db.execute("SELECT result FROM completed WHERE key = ?", (key,)).fetchone()
            return _decode(row[0]) if row is not None else None

    def record(self, key: str, result: dict[str, object]) -> None:
        """Insert exactly once. A duplicate raises without changing the prior result."""
        _key(key)
        data = _encode(result)
        with _storage_errors(), self._connection() as db:
            try:
                db.execute("INSERT INTO completed VALUES (?, ?)", (key, data))
            except sqlite3.IntegrityError:
                raise CheckpointError("checkpoint key already recorded") from None

    def count(self) -> int:
        with _storage_errors():
            return int(self._connection().execute("SELECT COUNT(*) FROM completed").fetchone()[0])
