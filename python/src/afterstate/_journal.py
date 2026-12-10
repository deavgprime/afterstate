"""Private durable ownership state and lifetime exclusion for Linux runtimes."""

import copy
import fcntl
import json
import os
import stat
import uuid
from pathlib import Path

VERSION = "afterstate-runtime/v1"
LIMIT = 1 << 20


class JournalError(RuntimeError):
    """A fixed diagnostic that contains no recovery data."""


def decode(data):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError
            result[key] = value
        return result

    def invalid(_value):
        raise ValueError

    if len(data) > LIMIT:
        raise JournalError("journal_invalid")
    try:
        return json.loads(data, object_pairs_hook=unique, parse_constant=invalid)
    except (ValueError, UnicodeError, RecursionError):
        raise JournalError("journal_invalid") from None


def encode(value):
    try:
        data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        if len(data) > LIMIT:
            raise ValueError
        return data
    except (ValueError, TypeError, RecursionError):
        raise JournalError("journal_invalid") from None


def _private(fd, directory=False):
    info = os.fstat(fd)
    correct_type = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    if (
        not correct_type
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
        or (not directory and info.st_nlink != 1)
    ):
        raise JournalError("journal_invalid")


def _directory(path, create):
    # Walk each component without following links, including parent directories.
    path = Path(os.path.abspath(path))
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(path.anchor, flags)
    try:
        for index, part in enumerate(path.parts[1:]):
            if create and index == len(path.parts) - 2:
                os.mkdir(part, 0o700, dir_fd=fd)
                os.fsync(fd)
            next_fd = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        _private(fd, directory=True)
        return path, fd
    except BaseException:
        os.close(fd)
        raise


class Journal:
    """Hold the same lock inode until all finalization work has finished."""

    def __init__(self, path, directory_fd, lock_fd, identity, state):
        self.path = path
        self._directory_fd = directory_fd
        self._lock_fd = lock_fd
        self._identity = copy.deepcopy(identity)
        self._state = copy.deepcopy(state)

    @classmethod
    def create(cls, path, identity, state):
        return cls._open(path, (identity, state))

    @classmethod
    def open(cls, path):
        return cls._open(path, None)

    @classmethod
    def _open(cls, path, initial):
        directory_fd = lock_fd = None
        try:
            path, directory_fd = _directory(path, create=initial is not None)
            flags = os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC
            if initial is not None:
                flags |= os.O_CREAT | os.O_EXCL
            lock_fd = os.open("lock", flags, 0o600, dir_fd=directory_fd)
            _private(lock_fd)
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise JournalError("journal_busy") from None
            journal = cls(path, directory_fd, lock_fd, {}, {})
            journal._check_lock()
            if initial is None:
                value = decode(journal.read_private("journal.json"))
                if (
                    not isinstance(value, dict)
                    or set(value) != {"version", "identity", "state"}
                    or value["version"] != VERSION
                    or not isinstance(value["identity"], dict)
                    or not isinstance(value["state"], dict)
                ):
                    raise JournalError("journal_invalid")
                journal._identity, journal._state = value["identity"], value["state"]
            else:
                journal._identity = copy.deepcopy(initial[0])
                journal.update(initial[1])
            return journal
        except BaseException as error:
            if lock_fd is not None:
                os.close(lock_fd)
            if directory_fd is not None:
                os.close(directory_fd)
            if isinstance(error, JournalError):
                raise
            if not isinstance(error, Exception):
                raise
            raise JournalError("journal_unavailable") from None

    @property
    def identity(self):
        return copy.deepcopy(self._identity)

    @property
    def state(self):
        return copy.deepcopy(self._state)

    def _check_lock(self):
        if self._lock_fd is None:
            raise JournalError("journal_closed")
        try:
            _private(self._lock_fd)
            current = os.stat("lock", dir_fd=self._directory_fd, follow_symlinks=False)
            held = os.fstat(self._lock_fd)
            if (current.st_dev, current.st_ino) != (held.st_dev, held.st_ino):
                raise JournalError("journal_invalid")
        except OSError:
            raise JournalError("journal_invalid") from None

    def read_private(self, name):
        self._check_lock()
        if Path(name).name != name:
            raise JournalError("journal_invalid")
        fd = None
        try:
            fd = os.open(
                name,
                os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=self._directory_fd,
            )
            _private(fd)
            with os.fdopen(fd, "rb") as stream:
                fd = None
                data = stream.read(LIMIT + 1)
            if len(data) > LIMIT:
                raise JournalError("journal_invalid")
            return data
        except OSError:
            raise JournalError("journal_unavailable") from None
        finally:
            if fd is not None:
                os.close(fd)

    def write_private(self, name, data):
        self._check_lock()
        if Path(name).name != name or not isinstance(data, bytes) or len(data) > LIMIT:
            raise JournalError("journal_invalid")
        fd = None
        try:
            fd = os.open(
                name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                0o600,
                dir_fd=self._directory_fd,
            )
            with os.fdopen(fd, "wb") as stream:
                fd = None
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.fsync(self._directory_fd)
        except OSError:
            raise JournalError("journal_write_failed") from None
        finally:
            if fd is not None:
                os.close(fd)

    def update(self, state):
        self._check_lock()
        data = encode({"version": VERSION, "identity": self._identity, "state": state})
        temporary = ".journal-" + uuid.uuid4().hex
        try:
            self.write_private(temporary, data)
            # Replacing state must never replace or unlink the lock inode.
            self._check_lock()
            os.replace(
                temporary,
                "journal.json",
                src_dir_fd=self._directory_fd,
                dst_dir_fd=self._directory_fd,
            )
            os.fsync(self._directory_fd)
            self._state = copy.deepcopy(state)
        except OSError:
            raise JournalError("journal_write_failed") from None
        finally:
            try:
                os.unlink(temporary, dir_fd=self._directory_fd)
            except OSError:
                pass

    def close(self):
        if self._lock_fd is not None:
            lock_fd, directory_fd = self._lock_fd, self._directory_fd
            self._lock_fd = None
            try:
                os.close(lock_fd)
            finally:
                os.close(directory_fd)
