"""Guest file archives cannot escape the requested host destination."""

import io
import os
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from afterstate._harbor_transfer import pack, unpack
from afterstate._runtime import RuntimeFailure


def archive(name, *, kind=tarfile.REGTYPE, size=1):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as output:
        item = tarfile.TarInfo(name)
        item.type = kind
        item.linkname = "../outside"
        item.size = size if kind == tarfile.REGTYPE else 0
        output.addfile(item, io.BytesIO(b"x" * item.size))
    return data.getvalue()


class ArchiveTests(unittest.TestCase):
    def test_existing_fifo_is_rejected_in_both_modes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            os.mkfifo(root / "file")
            for directory in (False, True):
                with self.subTest(directory=directory), self.assertRaises(RuntimeFailure):
                    unpack(
                        archive("file"), root if directory else root / "file", directory=directory
                    )

    def test_directory_enumeration_stops_at_budget(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for number in range(64):
                (root / str(number)).touch()
            original = os.scandir
            consumed = []

            class Scan:
                def __enter__(self):
                    self.entries = original(root)
                    return self

                def __exit__(self, *args):
                    self.entries.close()

                def __iter__(self):
                    return self

                def __next__(self):
                    entry = next(self.entries)
                    consumed.append(entry.name)
                    return entry

            with (
                patch("afterstate._harbor_transfer.os.scandir", return_value=Scan()),
                patch("afterstate._harbor_transfer.MAX_FILES", 2),
            ):
                with self.assertRaises(RuntimeFailure):
                    pack(root, directory=True)
            self.assertEqual(len(consumed), 3)

    def test_file_rename_and_directory_contents(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            (source / "nested").mkdir()
            (source / "nested/input").write_text("contents")
            unpack(pack(source, directory=True), root / "output", directory=True)
            self.assertEqual((root / "output/nested/input").read_text(), "contents")
            unpack(
                pack(source / "nested/input", directory=False, name="renamed"),
                root / "file",
                directory=False,
            )
            self.assertEqual((root / "file").read_text(), "contents")

    def test_rejects_guest_links_traversal_and_devices_before_writes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name, kind in [
                ("../outside", tarfile.REGTYPE),
                ("/outside", tarfile.REGTYPE),
                ("link", tarfile.SYMTYPE),
                ("hard", tarfile.LNKTYPE),
                ("fifo", tarfile.FIFOTYPE),
                ("device", tarfile.CHRTYPE),
            ]:
                with self.subTest(name=name), self.assertRaises(RuntimeFailure):
                    unpack(archive(name, kind=kind), root / "target", directory=True)
                self.assertFalse((root / "target").exists())

    def test_existing_destination_link_does_not_escape(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "target"
            target.mkdir()
            outside = root / "outside"
            outside.mkdir()
            (target / "nested").symlink_to(outside, target_is_directory=True)
            with self.assertRaises(RuntimeFailure):
                unpack(archive("nested/file"), target, directory=True)
            self.assertFalse((outside / "file").exists())
            (root / "file").symlink_to(outside / "file")
            with self.assertRaises(RuntimeFailure):
                unpack(archive("file"), root / "file", directory=False)

    def test_limits_and_source_links(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "file").write_bytes(b"x" * 64)
            with patch("afterstate._harbor_transfer.LIMIT", 32), self.assertRaises(RuntimeFailure):
                pack(root / "file", directory=False, name="file")
            with (
                patch("afterstate._harbor_transfer.MAX_FILES", 0),
                self.assertRaises(RuntimeFailure),
            ):
                unpack(archive("file"), root / "out", directory=True)
            (root / "link").symlink_to(root / "file")
            with self.assertRaises(RuntimeFailure):
                pack(root, directory=True)

    def test_file_download_rejects_directory_and_malformed_archive(self):
        with tempfile.TemporaryDirectory() as temporary:
            for data in (archive("dir", kind=tarfile.DIRTYPE), b"invalid"):
                with self.assertRaises(RuntimeFailure):
                    unpack(data, Path(temporary) / "out", directory=False)


if __name__ == "__main__":
    unittest.main()
