"""Only one OpenSkydive may control the computer at a time."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QLockFile, QStandardPaths


def acquire(name: str = "openskydive.lock") -> QLockFile | None:
    """Keep the result alive: the lock ends with it. None when another process has it.
    A lock left by a crash is taken over, because Qt checks whether its process still runs."""
    folder = Path(QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.GenericDataLocation)) / "OpenSkydive"
    folder.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(folder / name))
    lock.setStaleLockTime(0)
    return lock if lock.tryLock(100) else None
