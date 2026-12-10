"""Reference collector for one synthetic record in a new, private SQLite fixture.

This fixture never accepts an existing application database. A pass describes
logical visibility of its registered record, not storage erasure or isolation.
"""

import hashlib
import json
import os
import secrets
import sqlite3
import stat
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from client import AuditError, evaluate

VERSION = "afterstate/application/v1"
PHASES = ("prepared", "transitioned", "observed", "cleaned")
RECEIPTS = ("prepared", "transition", "observed", "cleanup")


@dataclass(frozen=True)
class Expected:
    session: str
    attempt: str
    contract: str
    store: str
    record: str


def fingerprint(contract):
    canonical = {key: contract[key] for key in ("version", "operation", "probe", "expectation")}
    return hashlib.sha256(json.dumps(canonical, separators=(",", ":")).encode()).hexdigest()


def evaluate_for(binary, evidence, expected):
    """Bind supplied evidence to the ledger captured before the operation."""
    try:
        if (
            not isinstance(expected, Expected)
            or evidence["store"] != expected.store
            or evidence["record"] != expected.record
            or fingerprint(evidence["contract"]) != expected.contract
        ):
            raise AuditError("application binding mismatch")
        for index, name in enumerate(RECEIPTS):
            binding = dict(vars(expected), sequence=index + 1, phase=PHASES[index])
            if evidence[name]["binding"] != binding:
                raise AuditError("application binding mismatch")
    except (KeyError, TypeError, AttributeError):
        raise AuditError("application binding mismatch") from None
    return evaluate(binary, evidence, application=True)


class SQLiteProbe:
    """Own a new disposable database with exclusive setup before caller access."""

    def __init__(self, directory):
        self.directory = Path(directory).absolute()
        self._root, self._descriptors, self._owned = -1, [], set()
        self._connection = None
        self._closed = False
        created = False
        try:
            self.directory.mkdir(mode=0o700)
            created = True
            self._root = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            self._directory_identity = self._identity(os.fstat(self._root))
            self.path = self.directory / "state.sqlite3"
            self.session, self.store, self.record, self.guard, self.incarnation = (
                secrets.token_hex(16) for _ in range(5)
            )
            self.marker = secrets.token_bytes(32)
            descriptor = os.open(
                self.path, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600
            )
            self._register(descriptor)
            self._original = self._identity(os.fstat(descriptor))
            # Keep the connection that creates the registered store. Reopening
            # its pathname for observation could select a substituted database.
            self._connection = sqlite3.connect(
                self.path.as_uri() + "?mode=rw", uri=True, timeout=0.25
            )
            with self._connection as connection:
                connection.execute("CREATE TABLE fixture_guard (value TEXT NOT NULL)")
                connection.execute(
                    "CREATE TABLE fixture_record (key TEXT PRIMARY KEY, owner TEXT, incarnation TEXT, marker BLOB)"
                )
                connection.execute("INSERT INTO fixture_guard VALUES (?)", (self.guard,))
                connection.execute(
                    "INSERT INTO fixture_record VALUES (?, ?, ?, ?)",
                    (self.record, self.session, self.incarnation, self.marker),
                )
            self._connection.execute("PRAGMA query_only = ON")
            if self.observe() != {"continuity": "verified", "state": "matching"}:
                raise AuditError("application preparation failed")
        except (AuditError, OSError, sqlite3.Error):
            try:
                if self._root >= 0:
                    self.cleanup()
                elif created:
                    os.rmdir(self.directory)
            finally:
                self._close()
            raise AuditError("application preparation failed") from None

    @staticmethod
    def _identity(info):
        return info.st_dev, info.st_ino

    def _register(self, descriptor):
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            os.close(descriptor)
            raise AuditError("owned file is not regular")
        self._descriptors.append(descriptor)
        self._owned.add(self._identity(info))

    def register_owned_file(self, path):
        """Register a fixture-created replacement before a controlled mutation."""
        path = Path(path)
        if path.parent != self.directory:
            raise AuditError("replacement outside owned directory")
        self._register(os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=self._root))

    @contextmanager
    def connect(self):
        """Open a separate connection for a controlled fixture mutation."""
        # Existing-file mode prevents a missing path creating an empty store.
        connection = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=0.25)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _alias(value):
        return (
            type(value) is str and len(value) == 32 and all(c in "0123456789abcdef" for c in value)
        )

    def _continuity(self):
        directory = os.stat(self.directory, follow_symlinks=False)
        info = os.stat(self.path, follow_symlinks=False)
        if (
            not stat.S_ISDIR(directory.st_mode)
            or self._identity(directory) != self._directory_identity
            or not stat.S_ISREG(info.st_mode)
            or self._identity(info) != self._original
        ):
            return "changed"
        return "verified"

    def observe(self):
        """Read the initialized store in a fresh transaction, without reopening."""
        try:
            if self._connection is None:
                return {"continuity": "error", "state": "error"}
            continuity = self._continuity()
            if continuity != "verified":
                return {"continuity": continuity, "state": "replaced"}
            # This disposable fixture supports quiescent rollback-journal stores.
            # Do not consume a foreign or unfinished journal as removal evidence.
            for suffix in ("-journal", "-wal", "-shm"):
                if os.path.lexists(str(self.path) + suffix):
                    return {"continuity": "error", "state": "error"}
            with self._connection as connection:
                connection.execute("BEGIN")
                if connection.execute("PRAGMA main.journal_mode").fetchone() != ("delete",):
                    return {"continuity": "error", "state": "error"}
                guards = connection.execute("SELECT value FROM fixture_guard LIMIT 2").fetchall()
                rows = connection.execute(
                    "SELECT owner, incarnation, marker FROM fixture_record WHERE key = ? LIMIT 2",
                    (self.record,),
                ).fetchall()
                # SQLite may refresh a cached journal mode on the first read.
                if connection.execute("PRAGMA main.journal_mode").fetchone() != ("delete",):
                    return {"continuity": "error", "state": "error"}
                if not guards:
                    result = {"continuity": "unknown", "state": "replaced"}
                elif len(guards) != 1 or not self._alias(guards[0][0]) or len(rows) > 1:
                    result = {"continuity": "error", "state": "error"}
                elif guards[0][0] != self.guard:
                    result = {"continuity": "changed", "state": "replaced"}
                elif not rows:
                    result = {"continuity": "verified", "state": "absent"}
                else:
                    owner, incarnation, marker = rows[0]
                    if (
                        not self._alias(owner)
                        or not self._alias(incarnation)
                        or type(marker) is not bytes
                        or len(marker) != 32
                    ):
                        result = {"continuity": "error", "state": "error"}
                    elif owner != self.session or incarnation != self.incarnation:
                        result = {"continuity": "verified", "state": "replaced"}
                    else:
                        result = {
                            "continuity": "verified",
                            "state": "matching" if marker == self.marker else "changed",
                        }
            if self._continuity() != "verified":
                return {"continuity": "changed", "state": "replaced"}
            return result
        except PermissionError:
            return {"continuity": "denied", "state": "denied"}
        except FileNotFoundError:
            return {"continuity": "unknown", "state": "replaced"}
        except (OSError, sqlite3.Error):
            return {"continuity": "error", "state": "error"}

    def prepare(self, expectation="remove"):
        if expectation not in ("remove", "retain"):
            raise AuditError("invalid application expectation")
        contract = dict(
            version=VERSION,
            operation="reset" if expectation == "remove" else "resume",
            probe="database_record",
            expectation=expectation,
        )
        expected = Expected(
            self.session, secrets.token_hex(16), fingerprint(contract), self.store, self.record
        )
        evidence = dict(version=VERSION, contract=contract, store=self.store, record=self.record)
        for index, name in enumerate(RECEIPTS):
            evidence[name] = dict(
                binding=dict(vars(expected), sequence=index + 1, phase=PHASES[index]),
                status="unknown",
                observations=[],
            )
        observation = self.observe()
        if observation != {"continuity": "verified", "state": "matching"}:
            raise AuditError("application preparation failed")
        evidence["prepared"].update(status="complete", observations=[observation])
        return evidence, expected

    def cleanup(self):
        """Close the reader, then remove registered files after writers have closed."""
        if self._closed:
            return
        self._close_connection()
        if (
            self._identity(os.stat(self.directory, follow_symlinks=False))
            != self._directory_identity
        ):
            raise AuditError("application cleanup ownership uncertain")
        entries = os.listdir(self._root)
        for name in entries:
            info = os.stat(name, dir_fd=self._root, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode) or self._identity(info) not in self._owned:
                raise AuditError("application cleanup ownership uncertain")
        for name in entries:
            os.unlink(name, dir_fd=self._root)
        if os.listdir(self._root):
            raise AuditError("application cleanup incomplete")
        os.rmdir(self.directory)
        self._close()

    def _close(self):
        if not self._closed:
            self._close_connection()
            for descriptor in self._descriptors:
                os.close(descriptor)
            if self._root >= 0:
                os.close(self._root)
            self._closed = True

    def _close_connection(self):
        if self._connection is not None:
            self._connection.close()
            self._connection = None
