"""Flash file system remount (sily.flashfs) on a real littlefs.

A RAM block device with 4 KB blocks, formatted and mounted by the unix
port's ``VfsLfs2`` at a path of its own, records the size of every read:
the remount's read size shows in them, its absence of time stamps in
``os.stat``.
"""

import os
import sys
import unittest

import vfs

from sily import flashfs

PATH = "/flashfs_test"
BLOCK = 4096


class RamBlocks:
    """Block device in RAM (extended interface), recording read sizes."""

    def __init__(self, blocks):
        self.data = bytearray(blocks * BLOCK)
        self.reads = []

    def readblocks(self, block, buf, offset=0):
        start = block * BLOCK + offset
        buf[:] = self.data[start : start + len(buf)]
        self.reads.append(len(buf))

    def writeblocks(self, block, buf, offset=0):
        start = block * BLOCK + offset
        self.data[start : start + len(buf)] = buf

    def ioctl(self, op, arg):
        if op == 4:
            return len(self.data) // BLOCK
        if op == 5:
            return BLOCK
        if op == 6:
            start = arg * BLOCK
            self.data[start : start + BLOCK] = b"\xff" * BLOCK
        return 0


def write(name, data):
    with open(PATH + "/" + name, "wb") as f:
        f.write(data)


def read(name):
    with open(PATH + "/" + name, "rb") as f:
        return f.read()


class Remount(unittest.TestCase):
    def setUp(self):
        self.bdev = RamBlocks(64)
        vfs.VfsLfs2.mkfs(self.bdev)
        vfs.mount(self.bdev, PATH)  # the port's default mount
        self.files = {"a.py": b"x" * 10000, "b.json": b'{"k": 1}', "c.log": bytes(range(256)) * 40}
        for name, data in self.files.items():
            write(name, data)

    def tearDown(self):
        vfs.umount(PATH)

    def test_files_kept_and_read_in_large_chunks(self):
        self.bdev.reads = []
        self.assertEqual(read("a.py"), self.files["a.py"])
        self.assertTrue(max(self.bdev.reads) <= 128, self.bdev.reads)  # the defaults
        self.assertTrue(flashfs.remount(self.bdev, PATH))
        self.bdev.reads = []
        for name, data in self.files.items():
            self.assertEqual(read(name), data)
        self.assertTrue(max(self.bdev.reads) >= flashfs.READSIZE, self.bdev.reads)
        self.assertEqual([n for n in self.bdev.reads if n % flashfs.READSIZE], [])

    def test_writes_after_remount_without_time_stamps(self):
        write("before", b"1")
        self.assertNotEqual(os.stat(PATH + "/before")[8], 0)  # the defaults stamp
        self.assertTrue(flashfs.remount(self.bdev, PATH))
        write("after", b"2" * 5000)
        with open(PATH + "/c.log", "ab") as f:
            f.write(b"tail")
        self.assertEqual(os.stat(PATH + "/after")[8], 0)
        self.assertEqual(read("after"), b"2" * 5000)
        self.assertEqual(read("c.log"), self.files["c.log"] + b"tail")
        vfs.umount(PATH)
        vfs.mount(self.bdev, PATH)  # what the next boot does first
        self.assertEqual(read("after"), b"2" * 5000)
        self.assertEqual(read("a.py"), self.files["a.py"])


class FakeVfs:
    """``vfs`` whose littlefs mount with options fails."""

    def __init__(self):
        self.calls = []

    def umount(self, path):
        self.calls.append(("umount", path))

    def VfsLfs2(self, bdev, **options):
        self.calls.append(("VfsLfs2", options))
        raise OSError(22)

    def mount(self, obj, path):
        self.calls.append(("mount", obj, path))


class Fallback(unittest.TestCase):
    def test_default_mount_restored(self):
        fake = FakeVfs()
        bdev = object()
        self.assertFalse(flashfs.remount(bdev, "/", fake))
        self.assertEqual(fake.calls[0], ("umount", "/"))
        self.assertEqual(fake.calls[-1], ("mount", bdev, "/"))
        self.assertEqual(
            fake.calls[1][1],
            {"readsize": 1024, "progsize": 32, "lookahead": 64, "mtime": False},
        )


class FlashBdev:
    pass


class AtBoot(unittest.TestCase):
    def setUp(self):
        self.saved = flashfs.remount
        self.calls = []
        flashfs.remount = lambda bdev: self.calls.append(bdev) or True
        self.module = FlashBdev()
        sys.modules["flashbdev"] = self.module

    def tearDown(self):
        flashfs.remount = self.saved
        del sys.modules["flashbdev"]

    def test_remounts_the_port_block_device(self):
        self.module.bdev = object()
        self.assertTrue(flashfs.at_boot())
        self.assertEqual(self.calls, [self.module.bdev])

    def test_nothing_without_a_partition(self):
        self.module.bdev = None
        self.assertFalse(flashfs.at_boot())
        self.assertEqual(self.calls, [])
