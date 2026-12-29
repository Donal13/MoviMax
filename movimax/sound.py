"""How loud a video is from moment to moment: the waveform on the timeline, and
the quiet parts in it."""

import math
import re
import time
from dataclasses import dataclass

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal

from . import ffmpeg
from .ffmpeg import LEVELS_PER_SECOND as RATE
from .project import MIN_CLIP

MARGIN = 0.2        # seconds of quiet to leave beside the sound


def level(db):
    """The level, 0 to 255, of a loudness in decibels below full scale."""
    return ffmpeg.level(10 ** (db / 10))


@dataclass(frozen=True)
class QuietPart:
    start: float            # timeline time
    end: float
    path: str
    source_start: float     # the same place in the file

    @property
    def duration(self):
        return self.end - self.start

    def has(self, path, t):
        """Is source time t of this file in here?"""
        return path == self.path and 0 <= t - self.source_start < self.duration


def quiet_parts(state, levels_of, limit, shortest):
    """The QuietParts of a timeline: at or below level `limit` for at least
    `shortest` seconds. `levels_of(clip)` returns (levels, whether that's all)."""
    found = []
    is_quiet = bytes(1 if n <= limit else 0 for n in range(256))
    run = re.compile(b"\x01{%d,}" % max(1, round(shortest * RATE)))
    for clip, start in zip(state.clips, state.starts()):
        levels, complete = levels_of(clip)
        if not clip.source.audio:
            continue
        first, last = math.floor(clip.start * RATE), math.ceil(clip.end * RATE - 0.01)
        heard = bytes(levels[first:last])
        if complete:        # the sound may stop before the picture does
            heard = heard.ljust(last - first, b"\0")
        for m in run.finditer(heard.translate(is_quiet)):
            a, b = clip.start, clip.end
            if m.start() > 0:
                a = clip.source.snap((first + m.start()) / RATE + MARGIN)
            if m.end() < last - first:
                b = clip.source.snap((first + m.end()) / RATE - MARGIN)
            a, b = max(a, clip.start), min(b, clip.end)
            if b - a >= MIN_CLIP:
                found.append(QuietPart(start + a - clip.start, start + b - clip.start,
                                       clip.source.path, a))
    return found


class _Task(QRunnable):
    def __init__(self, owner, source, track):
        super().__init__()
        self.owner, self.source, self.track = owner, source, track

    def run(self):
        key, waiting, sent = (self.source.path, self.track), b"", 0.0
        try:
            for piece in ffmpeg.loudness(self.source, self.track, self.owner.started):
                waiting += piece
                if time.monotonic() - sent > 0.3:       # no need to redraw all the time
                    self.owner.read.emit(key, waiting, False)
                    waiting, sent = b"", time.monotonic()
        except ffmpeg.MediaError:
            pass            # no waveform then
        except RuntimeError:
            return          # the app closed meanwhile
        try:
            self.owner.read.emit(key, waiting, True)
        except RuntimeError:
            pass


class Sounds(QObject):
    """Reads the loudness of files in the background, once each."""
    read = pyqtSignal(object, bytes, bool)
    changed = pyqtSignal()

    def __init__(self, parent):
        super().__init__(parent)
        self._levels = {}           # (path, track) -> levels so far
        self._complete = set()
        self._running = []
        self._closing = False
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)
        self.read.connect(self._read)

    def of(self, clip):
        """(levels so far, whether that's all) of the audio track a clip uses."""
        if not clip.source.audio or self._closing:
            return b"", True
        key = clip.source.path, clip.audio
        if key not in self._levels:
            self._levels[key] = bytearray()
            self._pool.start(_Task(self, clip.source, clip.audio))
        return self._levels[key], key in self._complete

    def progress(self, state):
        """How much of the sound in this timeline has been read, 0 to 1."""
        tracks = {(c.source.path, c.audio): c for c in state.clips}.values()
        total = sum(c.source.duration for c in tracks)
        done = sum(c.source.duration if complete else len(levels) / RATE
                   for c in tracks for levels, complete in [self.of(c)])
        return min(1.0, done / total) if total else 1.0

    def _read(self, key, levels, complete):
        self._levels[key] += levels
        if complete:
            self._complete.add(key)
        self.changed.emit()

    def started(self, process):
        """Called on the reading threads."""
        self._running.append(process)
        if self._closing:
            process.kill()

    def shut_down(self):
        self._closing = True
        self._pool.clear()
        for process in self._running:
            process.kill()
        self._pool.waitForDone(5000)
