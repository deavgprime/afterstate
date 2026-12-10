"""Bounded regular-file archives for the owned Harbor provider."""

import io
import os
import stat
import tarfile
from pathlib import Path, PurePosixPath

from ._runtime import RuntimeFailure

LIMIT = 16 << 20
MAX_FILES = 4096


def pack(source, *, directory, name=None):
    source = Path(source)
    if source.is_symlink() or (not source.is_dir() if directory else not source.is_file()):
        raise RuntimeFailure("transfer_source_invalid")
    paths = []
    pending = [source] if directory else []
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                if len(paths) >= MAX_FILES:
                    raise RuntimeFailure("transfer_limit_exceeded")
                if entry.is_symlink():
                    raise RuntimeFailure("transfer_source_invalid")
                path = Path(entry.path)
                paths.append(path)
                if entry.is_dir(follow_symlinks=False):
                    pending.append(path)
    paths = sorted(paths) if directory else [source]
    if len(paths) > MAX_FILES:
        raise RuntimeFailure("transfer_limit_exceeded")
    output = io.BytesIO()
    total = 0
    with tarfile.open(fileobj=output, mode="w") as archive:
        for path in paths:
            if path.is_symlink() or not (path.is_dir() or path.is_file()):
                raise RuntimeFailure("transfer_source_invalid")
            relative = str(path.relative_to(source)) if directory else name
            item = archive.gettarinfo(str(path), arcname=relative)
            if not (item.isfile() or item.isdir()):
                raise RuntimeFailure("transfer_source_invalid")
            total += item.size
            if total > LIMIT:
                raise RuntimeFailure("transfer_limit_exceeded")
            item.uid = item.gid = 0
            item.uname = item.gname = ""
            if item.isfile():
                with path.open("rb") as stream:
                    archive.addfile(item, stream)
            else:
                archive.addfile(item)
            if output.tell() > LIMIT:
                raise RuntimeFailure("transfer_limit_exceeded")
    if output.tell() > LIMIT:
        raise RuntimeFailure("transfer_limit_exceeded")
    return output.getvalue()


def unpack(payload, target, *, directory):
    """Reject links and traversal before extracting any guest-controlled member."""
    if len(payload) > LIMIT:
        raise RuntimeFailure("transfer_limit_exceeded")
    try:
        with tarfile.open(fileobj=io.BytesIO(payload), mode="r:") as archive:
            members = []
            total = 0
            for member in archive:
                path = PurePosixPath(member.name)
                total += member.size
                if (
                    path.is_absolute()
                    or ".." in path.parts
                    or not (member.isfile() or member.isdir())
                    or total > LIMIT
                    or len(members) >= MAX_FILES
                ):
                    raise RuntimeFailure("transfer_archive_invalid")
                members.append(member)
            target = Path(target)
            if target.is_symlink():
                raise RuntimeFailure("transfer_target_invalid")
            if not directory and (len(members) != 1 or not members[0].isfile()):
                raise RuntimeFailure("transfer_archive_invalid")
            root = target if directory else target.parent
            root.mkdir(parents=True, exist_ok=True)
            root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                for member in members:
                    parts = PurePosixPath(member.name).parts if directory else (target.name,)
                    current = os.dup(root_fd)
                    try:
                        directories = parts if member.isdir() else parts[:-1]
                        for part in directories:
                            try:
                                os.mkdir(part, 0o700, dir_fd=current)
                            except FileExistsError:
                                pass
                            child = os.open(
                                part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=current
                            )
                            os.close(current)
                            current = child
                        if member.isfile():
                            if not parts:
                                raise RuntimeFailure("transfer_archive_invalid")
                            fd = os.open(
                                parts[-1],
                                os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                                0o600,
                                dir_fd=current,
                            )
                            with os.fdopen(fd, "wb") as output:
                                info = os.fstat(output.fileno())
                                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                                    raise RuntimeFailure("transfer_target_invalid")
                                os.ftruncate(output.fileno(), 0)
                                stream = archive.extractfile(member)
                                output.write(stream.read(LIMIT + 1))
                    finally:
                        os.close(current)
            finally:
                os.close(root_fd)
    except (tarfile.TarError, OSError, ValueError):
        raise RuntimeFailure("transfer_unavailable") from None
