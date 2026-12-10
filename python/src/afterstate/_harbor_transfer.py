"""Bounded regular-file archives for the owned Harbor provider."""

import io
import tarfile
from itertools import islice
from pathlib import Path, PurePosixPath

from ._runtime import RuntimeFailure

LIMIT = 16 << 20
MAX_FILES = 4096


def pack(source, *, directory, name=None):
    source = Path(source)
    if source.is_symlink() or (not source.is_dir() if directory else not source.is_file()):
        raise RuntimeFailure("transfer_source_invalid")
    paths = sorted(islice(source.rglob("*"), MAX_FILES + 1)) if directory else [source]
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
            if directory:
                target.mkdir(parents=True, exist_ok=True)
                # Python's data filter additionally rejects existing destination links
                # that would escape the requested extraction directory.
                archive.extractall(target, members=members, filter="data")
            else:
                if len(members) != 1 or not members[0].isfile():
                    raise RuntimeFailure("transfer_archive_invalid")
                target.parent.mkdir(parents=True, exist_ok=True)
                import os

                fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd, "wb") as output:
                    stream = archive.extractfile(members[0])
                    output.write(stream.read(LIMIT + 1))
    except (tarfile.TarError, OSError, ValueError):
        raise RuntimeFailure("transfer_unavailable") from None
