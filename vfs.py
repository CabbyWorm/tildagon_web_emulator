"""Fake VFS module for the web emulator.

Replaces MicroPython's built-in vfs module. Provides mount/umount that
map block devices to real directories in the Pyodide filesystem, and a
stub VfsLfs2 class.
"""
import os

_mounts = {}  # path -> device


def mount(device, path, readonly=False):
    """Mount a block device at the given path.

    In the emulator this simply creates the directory (if it doesn't exist)
    and records the mount so umount() can clean up.
    """
    os.makedirs(path, exist_ok=True)
    _mounts[path] = device


def umount(path):
    """Unmount a previously mounted path."""
    if path in _mounts:
        del _mounts[path]
    else:
        raise OSError(f"not mounted: {path}")


class VfsLfs2:
    """Stub LittleFS2 VFS — only provides mkfs()."""

    @staticmethod
    def mkfs(device):
        """Format a device with LittleFS2.

        In the emulator this is a no-op — we pre-populate directories
        with the hexpansion app files instead.
        """
        pass
