"""A safety copy of edits that aren't saved yet, to offer again after a crash.

Every window keeps its own copy in the data folder, locked for as long as it
runs. A copy that nobody holds was left by a MoviMax that didn't close properly.
"""

import json
import os
import uuid
from datetime import datetime

from PyQt6.QtCore import QLockFile, QStandardPaths

from .project import save_project


def _folder():
    data = os.environ.get("MOVIMAX_DATA") or QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.AppLocalDataLocation)
    return os.path.join(data, "unsaved")


def _lock(path):
    lock = QLockFile(path + ".lock")
    lock.setStaleLockTime(0)        # however old: it counts while its program runs
    return lock if lock.tryLock(0) else None


class SafetyCopy:
    def __init__(self, path=None, lock=None):
        self.path, self._held = path, lock

    @property
    def exists(self):
        return self.path is not None

    def keep(self, state, project):
        """Write the state down. `project` is the file it would be saved to."""
        if self.path is None:
            os.makedirs(_folder(), exist_ok=True)
            path = os.path.join(_folder(), f"{uuid.uuid4().hex}.movimax")
            self._held = _lock(path)
            if self._held is None:
                raise OSError("the safety copy couldn't be locked")
            self.path = path
        save_project(state, self.path, project=project)

    def discard(self):
        if self.path is not None:
            try:
                os.remove(self.path)
            except OSError:
                pass
            self.release()

    def release(self):
        """Let go of it, but leave it for the next start."""
        if self._held:
            self._held.unlock()
        self.path = self._held = None

    @property
    def project(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                return json.load(f).get("project")
        except (OSError, ValueError, AttributeError):
            return None

    @property
    def time(self):
        return datetime.fromtimestamp(os.path.getmtime(self.path))


def left_behind():
    """The SafetyCopies of programs that are gone, newest first, now held by us."""
    try:
        names = os.listdir(_folder())
    except OSError:
        return []
    copies = []
    for name in names:
        path = os.path.join(_folder(), name)
        if name.endswith(".movimax"):
            lock = _lock(path)
            if lock and os.path.exists(path):
                copies.append(SafetyCopy(path, lock))
    return sorted(copies, key=lambda c: c.time, reverse=True)
