"""The export and shortcuts dialogs, and the panels for sound and quiet parts."""

import os
import sys
import time

from PyQt6.QtCore import QSettings, Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                             QFormLayout, QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget,
                             QMenu, QMessageBox, QProgressBar, QPushButton, QRadioButton, QSlider,
                             QToolButton, QVBoxLayout, QWidget, QWidgetAction)

from . import ffmpeg
from .background import Job
from .export import QUALITIES, Cancelled, Exporter, Settings, cannot_copy_reason, output_format
from .icons import icon
from .project import replace
from .timeline import timecode

SHORTCUTS = (
    ("Playing", (
        ("Space", "Play / pause"), ("← / →", "One frame back / forward"),
        ("Shift+← / →", "One second"), ("J / L", "Ten seconds"), ("↑ / ↓", "One minute"),
        ("Ctrl+← / →", "Previous / next cut"), ("Home / End", "Start / end"))),
    ("Cutting", (
        ("I / O", "Mark the start / end of a part"), ("Shift+drag", "Mark a part with the mouse"),
        ("Delete", "Remove the marked part, or the selected clip"),
        ("K", "Keep only the marked part"), ("E", "Save the marked part as its own video"),
        ("S", "Split at the playhead"), ("Q", "Find quiet parts"),
        ("Ctrl+D", "Duplicate the marked part, or the selected clip"),
        ("M", "Mute the clip"), ("Esc", "Clear the marks"),
        ("Ctrl+Z / Ctrl+Y", "Undo / redo"))),
    ("Timeline", (
        ("Drag a clip", "Change the order"), ("Drag a clip's edge", "Make it shorter or longer"),
        ("Ctrl+wheel", "Zoom"), ("Wheel", "Scroll"), ("Ctrl+0", "Show everything"))),
    ("Files", (
        ("Ctrl+I", "Add videos"), ("Ctrl+Shift+I", "Add videos at the playhead"),
        ("Ctrl+M", "Add music"), ("Ctrl+E", "Export"),
        ("Ctrl+O / Ctrl+S", "Open / save the project"))),
)


def show_shortcuts(parent):
    dialog = QDialog(parent)
    dialog.setWindowTitle("Keyboard and mouse")
    grid = QGridLayout(dialog)
    grid.setHorizontalSpacing(24)
    row = 0
    for title, keys in SHORTCUTS:
        grid.addWidget(QLabel(f"<b>{title}</b>"), row, 0, 1, 2)
        row += 1
        for key, what in keys:
            grid.addWidget(QLabel(key), row, 0)
            grid.addWidget(QLabel(what), row, 1)
            row += 1
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    buttons.rejected.connect(dialog.reject)
    grid.addWidget(buttons, row, 0, 1, 2)
    dialog.exec()


def show_in_folder(path):
    if sys.platform == "win32":
        import subprocess
        # Explorer needs the quotes exactly here, so build the line by hand
        subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))


class SoundtrackPanel(QFrame):
    """Song list and volumes. Shown beside the video once there is music."""
    edited = pyqtSignal(object)     # new State
    preview = pyqtSignal(object)    # State while a slider is still moving
    add_music = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.state = None
        self.setFixedWidth(250)
        self.list = QListWidget()
        self.list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.list.currentRowChanged.connect(lambda _: self._buttons())
        row = QHBoxLayout()
        self.add, self.up, self.down, self.remove = (
            self._button("music", "Add music…", self.add_music.emit),
            self._button("arrow_up", "Play earlier", lambda: self._move(-1)),
            self._button("arrow_down", "Play later", lambda: self._move(1)),
            self._button("trash", "Remove this song", self._remove))
        for b in (self.add, self.up, self.down):
            row.addWidget(b)
        row.addStretch()
        row.addWidget(self.remove)
        self.music = self._slider("music_volume")
        self.clips = self._slider("clip_volume")
        self.loop = self._check("Repeat until the video ends", "music_loop")
        self.fade = self._check("Fade in and out", "music_fade")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<b>Soundtrack</b>"))
        layout.addWidget(self.list, 1)
        layout.addLayout(row)
        layout.addWidget(QLabel("Music volume"))
        layout.addWidget(self.music)
        layout.addWidget(QLabel("Volume of the videos' own sound"))
        layout.addWidget(self.clips)
        layout.addWidget(self.loop)
        layout.addWidget(self.fade)

    def _button(self, name, tip, slot):
        b = QToolButton(autoRaise=True, toolTip=tip, icon=icon(name))
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.clicked.connect(lambda: slot())
        return b

    def _slider(self, field):
        s = QSlider(Qt.Orientation.Horizontal, maximum=100)
        s.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        def changed(value):
            s.setToolTip(f"{value}%")
            if self.state:
                state = replace(self.state, **{field: value / 100})
                (self.preview if s.isSliderDown() else self.edited).emit(state)
        s.valueChanged.connect(changed)
        s.sliderReleased.connect(lambda: changed(s.value()))
        return s

    def _check(self, text, field):
        c = QCheckBox(text)
        c.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        c.toggled.connect(lambda on: self.state and self.edited.emit(
            replace(self.state, **{field: on})))
        return c

    def set_state(self, state):
        row = self.list.currentRow()
        self.state = None       # filling in the controls isn't an edit
        self.list.clear()
        self.list.addItems([f"{s.name}  ({timecode(s.duration, 0)})" for s in state.songs])
        self.list.setCurrentRow(min(max(row, 0), len(state.songs) - 1))
        self.music.setValue(round(state.music_volume * 100))
        self.clips.setValue(round(state.clip_volume * 100))
        self.loop.setChecked(state.music_loop)
        self.fade.setChecked(state.music_fade)
        self.state = state
        self._buttons()

    def _buttons(self):
        row, n = self.list.currentRow(), self.list.count()
        self.up.setEnabled(row > 0)
        self.down.setEnabled(0 <= row < n - 1)
        self.remove.setEnabled(row >= 0)

    def _move(self, by):
        row = self.list.currentRow()
        songs = list(self.state.songs)
        songs[row], songs[row + by] = songs[row + by], songs[row]
        self.list.setCurrentRow(row + by)
        self.edited.emit(replace(self.state, songs=tuple(songs)))

    def _remove(self):
        songs = list(self.state.songs)
        del songs[self.list.currentRow()]
        self.edited.emit(replace(self.state, songs=tuple(songs)))


class ClipSoundMenu(QMenu):
    """The volume of one clip."""
    changed = pyqtSignal(float, bool, bool, bool)   # volume, muted, whole file, still moving

    def __init__(self, parent=None):
        super().__init__("Clip &volume", parent)
        self._filling = False
        self.name = QLabel()
        self.slider = QSlider(Qt.Orientation.Horizontal, maximum=100)
        self.slider.setMinimumWidth(220)
        self.percent = QLabel()
        self.percent.setMinimumWidth(self.percent.fontMetrics().horizontalAdvance("100%  "))
        self.mute = QCheckBox("Mute")
        self.everywhere = QPushButton("Use for every clip from this video")
        box = QWidget()
        grid = QGridLayout(box)
        grid.addWidget(self.name, 0, 0, 1, 2)
        grid.addWidget(self.slider, 1, 0)
        grid.addWidget(self.percent, 1, 1)
        grid.addWidget(self.mute, 2, 0, 1, 2)
        grid.addWidget(self.everywhere, 3, 0, 1, 2)
        content = QWidgetAction(self)
        content.setDefaultWidget(box)
        self.addAction(content)
        self.slider.valueChanged.connect(self._moved)
        self.slider.sliderReleased.connect(self._send)
        self.mute.toggled.connect(lambda _: self._send())
        self.everywhere.clicked.connect(self._send_to_all)

    def show_clip(self, clip, others):
        """`others`: whether more clips come from the same video."""
        self._filling = True
        name = self.fontMetrics().elidedText(clip.source.name, Qt.TextElideMode.ElideMiddle, 240)
        self.name.setText(name)
        self.slider.setValue(round(clip.volume * 100))
        self.percent.setText(f"{self.slider.value()}%")
        self.mute.setChecked(clip.muted)
        self.everywhere.setVisible(others)
        for w in (self.slider, self.mute, self.everywhere):
            w.setEnabled(bool(clip.source.audio))
        if not clip.source.audio:
            self.name.setText(f"{name} has no sound")
        self._filling = False

    def _moved(self, value):
        self.percent.setText(f"{value}%")
        if not self._filling and self.mute.isChecked():     # moving it means wanting to hear it
            self._filling = True
            self.mute.setChecked(False)
            self._filling = False
        self._send(moving=self.slider.isSliderDown())

    def _send(self, everywhere=False, moving=False):
        if not self._filling:
            self.changed.emit(self.slider.value() / 100, self.mute.isChecked(), everywhere, moving)

    def _send_to_all(self):
        self._send(everywhere=True)
        self.close()


class QuietBar(QFrame):
    """What counts as quiet, and what to do with the parts that are."""
    changed = pyqtSignal()
    go = pyqtSignal(int)            # -1: previous part, 1: next part
    keep = pyqtSignal(bool)         # the part at the playhead
    remove = pyqtSignal()
    closed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        saved = QSettings()
        self.level = QSlider(Qt.Orientation.Horizontal, minimum=-60, maximum=-15)
        self.level.setFixedWidth(150)
        self.level.setValue(saved.value("quiet/level", -38, int))
        self.level.setToolTip("Further right, louder sounds count as quiet too")
        self.shortest = QComboBox(toolTip="Shorter pauses are left alone")
        for seconds in (0.5, 1, 2, 3, 5, 10):
            self.shortest.addItem(f"{seconds:g} s or longer", float(seconds))
        self.shortest.setCurrentIndex(max(0, self.shortest.findData(
            saved.value("quiet/shortest", 1.0, float))))
        self.found = QLabel()
        self.found.setMinimumWidth(self.found.fontMetrics().horizontalAdvance("1000 parts, 1:00:00  "))
        self.previous = QToolButton(autoRaise=True, icon=icon("prev"), toolTip="Previous quiet part")
        self.next = QToolButton(autoRaise=True, icon=icon("next"), toolTip="Next quiet part")
        self.keep_this = QCheckBox("Keep this one")
        self.keep_this.setToolTip("Don't remove the quiet part at the playhead")
        self.remove_all = QPushButton("Remove them")
        self.close_bar = QToolButton(autoRaise=True, icon=icon("close"), toolTip="Close  (Esc)")
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 4, 10, 4)
        row.addWidget(QLabel("<b>Quiet parts</b>"))
        row.addSpacing(8)
        row.addWidget(QLabel("Silence"))
        row.addWidget(self.level)
        row.addWidget(QLabel("Soft sounds"))
        row.addWidget(self.shortest)
        row.addSpacing(8)
        row.addWidget(self.found)
        row.addStretch()
        for w in (self.previous, self.next, self.keep_this, self.remove_all, self.close_bar):
            row.addWidget(w)
        for w in self.findChildren(QWidget):
            w.setFocusPolicy(Qt.FocusPolicy.NoFocus)    # the keyboard stays with the video
        self.level.valueChanged.connect(self._settings)
        self.shortest.currentIndexChanged.connect(self._settings)
        self.previous.clicked.connect(lambda: self.go.emit(-1))
        self.next.clicked.connect(lambda: self.go.emit(1))
        self.keep_this.clicked.connect(self.keep)
        self.remove_all.clicked.connect(lambda: self.remove.emit())
        self.close_bar.clicked.connect(lambda: self.closed.emit())

    def _settings(self):
        saved = QSettings()
        saved.setValue("quiet/level", self.level.value())
        saved.setValue("quiet/shortest", self.shortest.currentData())
        self.changed.emit()

    def show_found(self, parts, read, here):
        """`parts`: (QuietPart, whether to remove it). `read`: how much of the sound
        is known, 0 to 1. `here`: the one of them at the playhead, if any."""
        going = [p for p, remove in parts if remove]
        if read < 1:
            self.found.setText(f"Listening… {read:.0%}")
        elif not parts:
            self.found.setText("None found")
        else:
            n = len(going)
            self.found.setText(f"{n} part{'' if n == 1 else 's'}, "
                               f"{timecode(sum(p.duration for p in going), 0)}")
        # Not before all of it is known, or it would miss the rest
        self.remove_all.setEnabled(bool(going) and read >= 1)
        self.previous.setEnabled(bool(parts))
        self.next.setEnabled(bool(parts))
        self.show_here(here)

    def show_here(self, here):
        self.keep_this.setEnabled(here is not None)
        self.keep_this.setChecked(here is not None and not here[1])


class ExportDialog(QDialog):

    """Choose how to export, then watch it happen."""

    def __init__(self, parent, state, suggested, music_offset=0.0, part=False):
        super().__init__(parent)
        self.setWindowTitle("Save marked part" if part else "Export video")
        self.setMinimumWidth(480)
        self.state, self.suggested, self.music_offset = state, suggested, music_offset
        self.exporter = None
        self.result_path = None
        saved = QSettings()

        self.exact = QRadioButton("Exact cuts (recommended)")
        self.fast = QRadioButton("Fast, with the original picture quality")
        self.fast_note = QLabel(wordWrap=True)
        self.fast_note.setIndent(22)
        reason = cannot_copy_reason(state)
        self.fast.setEnabled(not reason)
        self.exact.setChecked(True)
        if reason:
            self.fast_note.setText(f"Not available here: {reason}.")
        else:
            self.fast_note.setText("Clips can start a little early. Checking how much…")
            Job(self._find_early_starts, self._show_early_starts).start()

        width, height, _ = output_format(state)
        self.size = QComboBox()
        self.size.addItem(f"Same as the original ({width} × {height})", 0)
        for h in (2160, 1440, 1080, 720, 480):
            if h < min(width, height):
                self.size.addItem("4K" if h == 2160 else f"{h}p", h)
        self.quality = QComboBox()
        self.quality.addItems(QUALITIES)
        self.quality.setCurrentText(saved.value("export/quality", "High"))
        self.gpu = QCheckBox("Checking for a graphics card…", enabled=False)
        Job(lambda _: ffmpeg.gpu_encoder(), self._show_gpu).start()
        self.surround = QCheckBox("Keep surround sound (5.1)")
        has_surround = any(c.source.audio and c.source.audio[c.audio].channels >= 6
                           for c in state.clips)
        self.surround.setVisible(has_surround)

        self.options = QWidget()
        form = QFormLayout(self.options)
        form.setContentsMargins(22, 0, 0, 0)
        form.addRow("Size", self.size)
        form.addRow("Quality", self.quality)
        form.addRow("", self.gpu)
        self.exact.toggled.connect(self.options.setEnabled)

        self.setup = QWidget()
        layout = QVBoxLayout(self.setup)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel(f"MP4 video, {timecode(state.duration, 0)} long"))
        layout.addSpacing(6)
        for widget in (self.exact, self.options, self.fast, self.fast_note, self.surround):
            layout.addWidget(widget)

        self.bar = QProgressBar(maximum=1000, visible=False)
        self.status = QLabel(visible=False, wordWrap=True)
        self.go = QPushButton("Save as…", default=True)
        self.go.clicked.connect(self._start)
        self.close_button = QPushButton("Cancel")
        self.close_button.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(self.go)
        buttons.addWidget(self.close_button)
        outer = QVBoxLayout(self)
        for widget in (self.setup, self.status, self.bar):
            outer.addWidget(widget)
        outer.addSpacing(8)
        outer.addLayout(buttons)

    def _find_early_starts(self, _):
        return max(c.start - ffmpeg.keyframe_before(c.source, c.start)
                   for c in self.state.merged())

    def _show_early_starts(self, early, error):
        if error:
            self.fast.setEnabled(False)
            self.exact.setChecked(True)
            self.fast_note.setText("Not available for this file.")
        elif early < 0.05:
            self.fast_note.setText("The cuts line up, so nothing extra will show.")
        else:
            self.fast_note.setText("Clips can only start at certain points in the file. Here, up "
                                   f"to {early:.1f} seconds from before a cut will show.")

    def _show_gpu(self, found, error):
        if found:
            self.gpu.setText(f"Use the {found[1]} graphics card (faster)")
            self.gpu.setEnabled(True)
            self.gpu.setChecked(QSettings().value("export/gpu", True, bool))
        else:
            self.gpu.setVisible(False)

    def _start(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save video", self.suggested, "MP4 video (*.mp4)")
        if path:
            if not path.lower().endswith(".mp4"):
                path += ".mp4"
                if os.path.exists(path) and QMessageBox.question(
                        self, "MoviMax", f"“{os.path.basename(path)}” already exists. Replace it?"
                ) != QMessageBox.StandardButton.Yes:
                    return
            self.begin(path)

    def begin(self, path):
        saved = QSettings()
        saved.setValue("export/quality", self.quality.currentText())
        if self.gpu.isEnabled():
            saved.setValue("export/gpu", self.gpu.isChecked())
        settings = Settings(self.fast.isChecked(), self.size.currentData(),
                            self.quality.currentText(),
                            self.gpu.isEnabled() and self.gpu.isChecked(),
                            not self.surround.isHidden() and self.surround.isChecked())
        self.setup.setEnabled(False)
        self.go.setVisible(False)
        self.close_button.setEnabled(True)
        self.bar.setVisible(True)
        self.bar.setValue(0)
        self.status.setVisible(True)
        self.status.setText("Starting…")
        self.started = time.monotonic()
        self.path = path

        def work(report):
            self.exporter.progress = report
            self.exporter.run()
        self.exporter = Exporter(self.state, path, settings, music_offset=self.music_offset)
        job = Job(work, self._finished)
        job.progress.connect(self._progress)
        job.start()

    def _progress(self, done):
        if self.exporter is None:
            return
        self.bar.setValue(round(done * 1000))
        spent = time.monotonic() - self.started
        if spent > 3 and done > 0.02:
            left = spent / done - spent
            self.status.setText(f"Saving {os.path.basename(self.path)}: about "
                                f"{timecode(left, 0)} left")
        else:
            self.status.setText(f"Saving {os.path.basename(self.path)}…")

    def _finished(self, _, error):
        self.exporter = None
        if error is None:
            self.result_path = self.path
            self.accept()
            return
        self.setup.setEnabled(True)
        self.go.setVisible(True)
        self.close_button.setEnabled(True)
        self.bar.setVisible(False)
        self.status.setVisible(False)
        if not isinstance(error, Cancelled):
            text, _, details = str(error).partition("\n")
            box = QMessageBox(QMessageBox.Icon.Warning, "MoviMax", text or repr(error),
                              QMessageBox.StandardButton.Close, self)
            box.setDetailedText(details)
            box.exec()

    def reject(self):
        if self.exporter:       # first stop the export; the choices come back
            self.close_button.setEnabled(False)
            self.status.setText("Stopping…")
            self.exporter.cancel()
        else:
            super().reject()
