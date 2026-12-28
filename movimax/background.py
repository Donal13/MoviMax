"""Run slow work on a thread and get the answer back on the GUI thread."""

import threading

from PyQt6.QtCore import QObject, pyqtSignal

_running = set()


class Job(QObject):
    progress = pyqtSignal(float)
    finished = pyqtSignal(object, object)       # result, error

    def __init__(self, work, done):
        """`work(report_progress)` runs on a thread; `done(result, error)` here."""
        super().__init__()
        self._work = work
        self.finished.connect(done)
        self.finished.connect(lambda *_: _running.discard(self))

    def start(self):
        _running.add(self)
        threading.Thread(target=self._run, daemon=True).start()
        return self

    def _run(self):
        result = error = None
        try:
            result = self._work(self.progress.emit)
        except Exception as e:      # handed to `done`, which decides what to say
            error = e
        try:
            self.finished.emit(result, error)
        except RuntimeError:
            pass                    # the app closed meanwhile
