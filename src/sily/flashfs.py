"""Mount options of the flash file system, chosen for latency.

MicroPython's ESP32 port mounts the ``vfs`` partition with ``VfsLfs2``'s
defaults: 32-byte reads through a 128-byte cache, a lookahead of 256
blocks, a time stamp on every file. littlefs calls the partition object
once per read (about 85 us on the T3S3 whatever the size), so its rare
maintenance on a nearly full partition (compacting the journal
directory's metadata, scanning for free blocks) blocked the application
for thousands of reads: 0.5 to 2.5 s seen in a journal write or sync.
With `READSIZE` (a 4 KB cache), a lookahead over all 512 blocks and no
time stamps, the longest journal operation measured on a board fell from
1.5 s to 0.2 s (``docs/measurements.md``). The flash keeps none of these
options: a remount needs no format and keeps every file.

`at_boot` runs from ``boot.py``, before anything opens a file.
"""

READSIZE = 1024
# The port's default: a larger one pads every commit, so more compactions.
PROGSIZE = 32
# In bytes, one bit per block: the 512 blocks of the 2 MB partition.
LOOKAHEAD = 64


def remount(bdev, path="/", vfs_module=None):
    """Remount the littlefs on bdev at path with the options above.

    Returns True when mounted with them. If that mount fails, the default
    mount is restored and False returned: the board keeps its files and
    starts as before. vfs_module: ``vfs`` (tests give another).
    """
    if vfs_module is None:
        import vfs as vfs_module
    vfs_module.umount(path)
    try:
        fs = vfs_module.VfsLfs2(
            bdev, readsize=READSIZE, progsize=PROGSIZE, lookahead=LOOKAHEAD, mtime=False
        )
        vfs_module.mount(fs, path)
    except OSError:
        vfs_module.mount(bdev, path)
        return False
    return True


def at_boot():
    """Remount the root file system (``boot.py``); False if not done."""
    from flashbdev import bdev

    if bdev is None:
        return False
    return remount(bdev)
