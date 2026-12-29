"""The main window: menus, toolbar, and how the parts work together."""

import os

from PyQt6.QtCore import QEvent, QSettings, QSize, Qt, QTimer
from PyQt6.QtGui import QAction, QDesktopServices, QGuiApplication, QKeySequence
from PyQt6.QtCore import QUrl
from PyQt6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QLabel, QMainWindow, QMenu,
                             QMessageBox, QSizePolicy, QSlider, QToolButton, QVBoxLayout, QWidget)

from . import __version__, ffmpeg
from .background import Job
from .dialogs import (ClipSoundMenu, ExportDialog, QuietBar, SoundtrackPanel, show_in_folder,
                      show_shortcuts)
from .icons import icon
from .player import Player
from .project import (EPS, Clip, History, ProjectError, Song, State, load_project, replace,
                      save_project)
from .recovery import SafetyCopy, left_behind
from .sound import level, quiet_parts
from .timeline import Timeline, timecode

VIDEO = ("mp4 m4v mov mkv webm avi wmv flv mpg mpeg m2v ts mts m2ts vob ogv 3gp 3g2 asf divx f4v "
         "mxf rm rmvb").split()
MUSIC = "mp3 m4a aac wav flac ogg oga opus wma aif aiff ac3 mka".split()
PROJECT_FILTER = "MoviMax project (*.movimax)"


def _filter(name, extensions):
    # Linux file names are case sensitive
    pattern = " ".join(f"*.{e} *.{e.upper()}" for e in extensions)
    return f"{name} ({pattern});;All files (*)"


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.history = History()
        self.project_path = None
        self.saved_state = self.history.state       # what is safely on disk
        self.exported_state = None
        self.busy = 0
        self._seek_to = None
        self._quiet = []            # (QuietPart, whether to remove it)
        self._quiet_kept = set()    # (path, source time) of those to leave in
        self.safety = SafetyCopy()
        self._safety_timer = QTimer(self, interval=1000, singleShot=True)
        self._safety_timer.timeout.connect(self._keep_safe)

        self.player = Player(self)
        self.timeline = Timeline()
        self.soundtrack = SoundtrackPanel()
        self.clip_sound = ClipSoundMenu(self)
        self.quiet_bar = QuietBar()
        self.quiet_bar.hide()
        self.hint = QLabel("Drop videos here, or click Add videos",
                           alignment=Qt.AlignmentFlag.AlignCenter)
        self.hint.setStyleSheet("background: #1b1b1b; color: #999; font-size: 18px;")
        self.player.view.addWidget(self.hint)
        self.player.view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.player.view.setMinimumSize(320, 180)

        self._make_actions()
        self._make_layout()
        self._make_menus()
        self._connect()
        self.setAcceptDrops(True)
        self.setMinimumSize(900, 560)
        settings = QSettings()
        if not self.restoreGeometry(settings.value("geometry", b"")):
            self.resize(1200, 800)
        self.volume.setValue(settings.value("volume", 80, int))
        self.refresh()
        QTimer.singleShot(0, self._watch_video_windows)
        Job(lambda _: ffmpeg.gpu_encoder(), lambda *_: None).start()    # ready for the first export

    # --- building ---

    def _action(self, text, slot, keys=(), picture=None, tip=None):
        a = QAction(text, self)
        if picture:
            a.setIcon(icon(picture))
        keys = [keys] if isinstance(keys, str) else list(keys)
        a.setShortcuts([QKeySequence(k) for k in keys])
        a.setToolTip((tip or text) + (f"  ({keys[0]})" if keys else ""))
        a.triggered.connect(lambda: slot())
        self.addAction(a)
        return a

    def _make_actions(self):
        act = self._action
        self.a_new = act("&New", self.new_project, "Ctrl+N", "new")
        self.a_open = act("&Open project…", self.open_project, "Ctrl+O", "open")
        self.a_save = act("&Save project", self.save, "Ctrl+S", "save")
        self.a_save_as = act("Save project &as…", self.save_as, "Ctrl+Shift+S")
        self.a_add = act("&Add videos", self.add_videos, "Ctrl+I", "add_video",
                         "Add videos to the end of the timeline")
        self.a_add_here = act("Add videos at the &playhead", self.add_videos_here, "Ctrl+Shift+I")
        self.a_music = act("Add &music", self.add_music, "Ctrl+M", "music",
                           "Add a soundtrack under the video")
        self.a_export = act("&Export", self.export, "Ctrl+E", "export", "Save it all as one MP4")
        self.a_quit = act("&Quit", self.close, "Ctrl+Q")
        self.a_undo = act("&Undo", self.undo, "Ctrl+Z", "undo")
        self.a_redo = act("&Redo", self.redo, ("Ctrl+Y", "Ctrl+Shift+Z"), "redo")
        self.a_in = act("Mark &start", self.mark_in, "I", "mark_in",
                        "Mark the start of a part at the playhead")
        self.a_out = act("Mark &end", self.mark_out, "O", "mark_out",
                         "Mark the end of a part at the playhead")
        self.a_unmark = act("&Clear marks", self.escape, "Esc")
        self.a_remove = act("&Remove", self.remove, ("Del", "Backspace"), "trash",
                            "Remove the marked part, or the selected clip")
        self.a_keep = act("&Keep only", self.keep, "K", "keep",
                          "Remove everything except the marked part")
        self.a_clip = act("Save &part", self.export_part, "E", "save_clip",
                          "Save just the marked part (or the selected clip) as its own MP4")
        self.a_split = act("S&plit", self.split, "S", "split", "Split the clip at the playhead")
        self.a_duplicate = act("&Duplicate", self.duplicate, "Ctrl+D")
        self.a_quiet = act("&Quiet parts", self.toggle_quiet, "Q", "quiet",
                           "Find the quiet parts, to remove them")
        self.a_quiet.setCheckable(True)
        self.a_sound = self.clip_sound.menuAction()
        self.a_sound.setIcon(icon("volume"))
        self.a_sound.setToolTip("Volume of the selected clip, or else the one at the playhead")
        self.a_mute = act("&Mute clip", self.mute_clip, "M")
        self.a_mute.setCheckable(True)
        self.a_play = act("&Play", self.player.toggle, "Space", "play")
        self.a_home = act("Go to the start", lambda: self.go(0), "Home", "first")
        self.a_end = act("Go to the end", lambda: self.go(self.state.duration), "End", "last")
        self.a_prev = act("One frame back", lambda: self.step_frame(-1), "Left", "prev")
        self.a_next = act("One frame forward", lambda: self.step_frame(1), "Right", "next")
        self.a_prev_cut = act("Previous cut", lambda: self.go_cut(-1), "Ctrl+Left")
        self.a_next_cut = act("Next cut", lambda: self.go_cut(1), "Ctrl+Right")
        for key, seconds in (("Shift+Left", -1), ("Shift+Right", 1), ("J", -10), ("L", 10),
                             ("Up", -60), ("Down", 60)):
            act("", lambda s=seconds: self.go(self.here + s), key)
        self.a_zoom_in = act("Zoom &in", lambda: self.timeline.zoom(1.6), ("Ctrl++", "Ctrl+="),
                             "zoom_in")
        self.a_zoom_out = act("Zoom &out", lambda: self.timeline.zoom(1 / 1.6), "Ctrl+-", "zoom_out")
        self.a_fit = act("Show &everything", self.timeline.fit, "Ctrl+0", "zoom_fit")
        self.a_keys = act("&Keyboard and mouse", lambda: show_shortcuts(self), "F1", "keyboard")
        self.a_about = act("&About MoviMax", self.about)

    def _make_layout(self):
        bar = self.addToolBar("Main")
        bar.setMovable(False)
        bar.setIconSize(QSize(26, 26))
        bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        bar.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        for group in ((self.a_add, self.a_music), (self.a_undo, self.a_redo),
                      (self.a_in, self.a_out), (self.a_remove, self.a_keep, self.a_clip),
                      (self.a_split, self.a_sound), (self.a_quiet,)):
            bar.addActions(group)
            bar.addSeparator()
        bar.widgetForAction(self.a_sound).setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        bar.addWidget(spacer)
        bar.addAction(self.a_export)

        self.clock = QLabel()
        self.clock.setMinimumWidth(190)
        self.info = QLabel()
        self.info.setMinimumWidth(190)
        self.info.setStyleSheet("color: #5aaaff;")
        self.speed = QComboBox(toolTip="Playback speed (only while watching)")
        for rate in (0.5, 1, 1.5, 2, 4):
            self.speed.addItem(f"{rate:g}×", rate)
        self.speed.setCurrentIndex(1)
        self.speed.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.volume = QSlider(Qt.Orientation.Horizontal, maximum=100)
        self.volume.setFixedWidth(110)
        self.volume.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.mute = QToolButton(autoRaise=True, checkable=True, icon=icon("volume"),
                                toolTip="Mute (only while watching)")
        self.mute.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        transport = QHBoxLayout()
        transport.setContentsMargins(10, 4, 10, 4)
        transport.addWidget(self.clock)
        transport.addWidget(self.info)
        transport.addStretch()
        for a in (self.a_home, self.a_prev, self.a_play, self.a_next, self.a_end):
            transport.addWidget(self._tool(a, 34 if a is self.a_play else 24))
        transport.addStretch()
        for w in (self.speed, self.mute, self.volume):
            transport.addWidget(w)
        transport.addSpacing(16)
        for a in (self.a_zoom_out, self.a_zoom_in, self.a_fit):
            transport.addWidget(self._tool(a, 22))

        top = QHBoxLayout()
        top.setSpacing(0)
        top.addWidget(self.player.view, 1)
        top.addWidget(self.soundtrack)
        centre = QWidget()
        layout = QVBoxLayout(centre)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(top, 1)
        layout.addLayout(transport)
        layout.addWidget(self.quiet_bar)
        layout.addWidget(self.timeline)
        self.setCentralWidget(centre)
        self.statusBar()

    def _tool(self, action, size):
        b = QToolButton(autoRaise=True)
        b.setDefaultAction(action)
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        b.setIconSize(QSize(size, size))
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        return b

    def _make_menus(self):
        def menu(title, *groups):
            m = self.menuBar().addMenu(title)
            for n, group in enumerate(groups):
                if n:
                    m.addSeparator()
                m.addActions(group)
            return m
        menu("&File", (self.a_new, self.a_open, self.a_save, self.a_save_as),
             (self.a_add, self.a_add_here, self.a_music), (self.a_export, self.a_clip),
             (self.a_quit,))
        menu("&Edit", (self.a_undo, self.a_redo), (self.a_in, self.a_out, self.a_unmark),
             (self.a_remove, self.a_keep, self.a_split, self.a_duplicate),
             (self.a_sound, self.a_mute), (self.a_quiet,))
        menu("&View", (self.a_play, self.a_home, self.a_end, self.a_prev, self.a_next,
                       self.a_prev_cut, self.a_next_cut),
             (self.a_zoom_in, self.a_zoom_out, self.a_fit))
        menu("&Help", (self.a_keys, self.a_about))

    def _connect(self):
        self._seek_timer = QTimer(self, interval=40, singleShot=True)
        self._seek_timer.timeout.connect(self._seek_now)
        t = self.timeline
        t.seek.connect(self.scrub)
        t.selected_changed.connect(self._update_actions)
        t.marks_changed.connect(self._update_actions)
        t.edited.connect(self.edit)
        t.peek.connect(self.player.peek)
        t.menu.connect(self._clip_menu)
        t.sounds.changed.connect(self._find_quiet)
        p = self.player
        p.moved.connect(self._moved)
        p.playing_changed.connect(self._playing)
        p.failed.connect(lambda text: self.say(f"Preview problem: {text}"))
        self.speed.currentIndexChanged.connect(lambda _: p.set_rate(self.speed.currentData()))
        self.volume.valueChanged.connect(self._volume)
        self.mute.toggled.connect(self._volume)
        s = self.soundtrack
        s.edited.connect(lambda state: self.edit(state))
        s.preview.connect(p.set_state)
        s.add_music.connect(self.add_music)
        self.clip_sound.aboutToShow.connect(self._show_clip_sound)
        self.clip_sound.changed.connect(self._set_clip_sound)
        q = self.quiet_bar
        q.changed.connect(self._find_quiet)
        q.go.connect(self.go_quiet)
        q.keep.connect(self.keep_quiet)
        q.remove.connect(self.remove_quiet)
        q.closed.connect(self.close_quiet)

    def _watch_video_windows(self):
        """The video picture is a native window of its own, which would swallow
        clicks and dropped files."""
        for w in QGuiApplication.allWindows():
            if w.metaObject().className() == "QVideoWindow":
                w.installEventFilter(self)

    def eventFilter(self, thing, event):
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress:
            self.player.toggle()
            return True
        if kind in (QEvent.Type.DragEnter, QEvent.Type.DragMove):
            self.dragEnterEvent(event)
            return True
        if kind == QEvent.Type.Drop:
            self.dropEvent(event)
            return True
        return super().eventFilter(thing, event)

    # --- state ---

    @property
    def state(self):
        return self.history.state

    @property
    def here(self):
        """The playhead, including a jump that is about to happen."""
        return self.player.position if self._seek_to is None else self._seek_to

    def edit(self, state, position=None):
        if self.history.push(state):
            self.refresh(position)
            self._safety_timer.start()

    def refresh(self, position=None):
        """Show the current state everywhere."""
        state = self.state
        self._seek_to = None
        self.timeline.set_state(state)
        self.player.set_state(state, position)
        self.soundtrack.set_state(state)
        self.soundtrack.setVisible(bool(state.songs))
        if not state.clips:
            self.player.view.setCurrentWidget(self.hint)
        elif self.player.view.currentWidget() is self.hint:
            self.player.view.setCurrentWidget(self.player.deck.view)
        self._moved(self.player.position)
        self._update_actions()
        self._find_quiet()

    def _update_actions(self):
        state, t = self.state, self.timeline
        has, marked = bool(state.clips), t.marked is not None
        chosen = marked or t.selected is not None
        for a in (self.a_export, self.a_in, self.a_out, self.a_split, self.a_add_here, self.a_sound,
                  self.a_mute, self.a_quiet, self.a_play, self.a_home,
                  self.a_end, self.a_prev, self.a_next, self.a_prev_cut, self.a_next_cut,
                  self.a_zoom_in, self.a_zoom_out, self.a_fit):
            a.setEnabled(has)
        for a in (self.a_remove, self.a_clip, self.a_duplicate):
            a.setEnabled(has and chosen)
        self.a_keep.setEnabled(has and marked)
        self.a_unmark.setEnabled(t.mark_in is not None or t.mark_out is not None
                                 or not self.quiet_bar.isHidden())
        i = self._sound_clip()
        self.a_mute.setChecked(i is not None and state.clips[i].muted)
        self.a_undo.setEnabled(bool(self.history.past))
        self.a_redo.setEnabled(bool(self.history.future))
        self.a_save.setEnabled(has or bool(state.songs))
        self.a_save_as.setEnabled(self.a_save.isEnabled())
        if marked:
            self.info.setText(f"Marked: {timecode(t.mark_out - t.mark_in)}")
        else:
            self.info.setText("Now mark the end" if t.mark_in is not None else
                              "Now mark the start" if t.mark_out is not None else "")
        name = os.path.basename(self.project_path) if self.project_path else "Untitled"
        star = "*" if state != self.saved_state and (has or state.songs) else ""
        self.setWindowTitle(f"{name}{star} - MoviMax")

    def say(self, text, seconds=8):
        self.statusBar().showMessage(text, seconds * 1000)

    # --- moving about ---

    def scrub(self, t):
        """Jump, but let the decoder keep up while the mouse is dragging."""
        self._seek_to = t
        self.timeline.set_position(t)
        self._show_time(t)
        if not self._seek_timer.isActive():
            self._seek_timer.start()

    def _seek_now(self):
        if self._seek_to is not None:
            t, self._seek_to = self._seek_to, None
            self.player.seek(t)

    def go(self, t):
        if self.state.clips:
            t = self.state.snap(max(0.0, min(t, self.state.duration)))
            self.timeline.set_position(t, follow=True)
            self.scrub(t)

    def step_frame(self, direction):
        self.player.pause()
        found = self.state.locate(self.here)
        if found:
            self.go(self.here + direction / float(self.state.clips[found[0]].source.fps))

    def go_cut(self, direction):
        cuts = [*self.state.starts(), self.state.duration]
        beyond = [c for c in cuts if (c - self.here) * direction > 0.02]
        if beyond:
            self.go(min(beyond) if direction > 0 else max(beyond))

    def _moved(self, t):
        if self._seek_to is None:
            self.timeline.set_position(t, follow=self.player.playing)
            self._show_time(t)

    def _show_time(self, t):
        self.clock.setText(f"{timecode(t)} / {timecode(self.state.duration)}")
        if not self.quiet_bar.isHidden():
            self.quiet_bar.show_here(self._quiet_here())

    def _playing(self, on):
        self.a_play.setIcon(icon("pause" if on else "play"))
        self.a_play.setText("&Pause" if on else "&Play")

    def _volume(self):
        muted = self.mute.isChecked()
        self.mute.setIcon(icon("muted" if muted else "volume"))
        self.player.set_volume(0 if muted else self.volume.value() / 100)

    # --- editing ---

    def _cut_point(self):
        return self.state.snap(self.here)

    def mark_in(self):
        t, out = self._cut_point(), self.timeline.mark_out
        self.timeline.set_marks(t, out if out is not None and out > t else None)

    def mark_out(self):
        t, start = self._cut_point(), self.timeline.mark_in
        self.timeline.set_marks(start if start is not None and start < t else None, t)

    def remove(self):
        marked, i = self.timeline.marked, self.timeline.selected
        if marked:
            self.timeline.set_marks(None, None)
            self.edit(self.state.remove_range(*marked), marked[0])
        elif i is not None:
            start = self.state.starts()[i]
            self.timeline.select(None)
            self.edit(self.state.remove_clip(i), start)

    def keep(self):
        marked = self.timeline.marked
        if marked:
            self.timeline.set_marks(None, None)
            self.timeline.select(None)
            self.edit(self.state.keep_range(*marked), 0.0)

    def split(self):
        t = self._cut_point()
        state = self.state.split(t)
        if state is self.state:
            self.say("There is already a cut here.")
        else:
            self.edit(state, t)
            self.timeline.select(state.locate(t)[0])

    def duplicate(self):
        marked, i = self.timeline.marked, self.timeline.selected
        if marked:
            copies, at = self.state.keep_range(*marked).clips, marked[1]
        elif i is not None:
            copies = (self.state.clips[i],)
            at = self.state.starts()[i] + copies[0].duration
        else:
            return
        self.timeline.set_marks(None, None)
        self.edit(self.state.insert(copies, at), at)
        self.timeline.select(self.state.locate(at)[0])

    def undo(self):
        self.history.undo()
        self.refresh()
        self._safety_timer.start()

    def redo(self):
        self.history.redo()
        self.refresh()
        self._safety_timer.start()

    def escape(self):
        if self.quiet_bar.isHidden():
            self.timeline.set_marks(None, None)
        else:
            self.close_quiet()

    # --- volume of a clip ---

    def _sound_clip(self):
        """The clip whose volume the controls change."""
        if self.timeline.selected is not None:
            return self.timeline.selected
        found = self.state.locate(self.here)
        return found and found[0]

    def _show_clip_sound(self):
        i = self._sound_clip()
        if i is None:
            return
        self.timeline.select(i)         # so that it's clear which one this is about
        clip = self.state.clips[i]
        self.clip_sound.show_clip(clip, sum(c.source.path == clip.source.path
                                            for c in self.state.clips) > 1)

    def _set_clip_sound(self, volume, muted, whole_file, moving):
        i = self._sound_clip()
        if i is None:
            return
        state = self.state.set_sound(i, volume, muted, whole_file)
        if moving:
            self.player.set_state(state)
            self.timeline.set_state(state)
        else:
            self.edit(state)

    def mute_clip(self):
        i = self._sound_clip()
        if i is not None:
            clip = self.state.clips[i]
            self.edit(self.state.set_sound(i, clip.volume, not clip.muted))

    # --- quiet parts ---

    def toggle_quiet(self):
        if self.quiet_bar.isHidden():
            self.quiet_bar.show()
            self._find_quiet()
            self._update_actions()
        else:
            self.close_quiet()

    def close_quiet(self):
        self.quiet_bar.hide()
        self._quiet_kept.clear()
        self._find_quiet()
        self._update_actions()

    def _find_quiet(self):
        """Bring the quiet parts up to date with the clips, settings and sound."""
        if not self.state.clips:
            self.quiet_bar.hide()
        on = not self.quiet_bar.isHidden()
        self.a_quiet.setChecked(on)
        if not on:
            if self._quiet or self.timeline.quiet_limit is not None:
                self._quiet = []
                self.timeline.set_quiet([], None)
            return
        limit, sounds = level(self.quiet_bar.level.value()), self.timeline.sounds
        parts = quiet_parts(self.state, sounds.of, limit, self.quiet_bar.shortest.currentData())
        self._quiet = [(p, not any(p.has(*kept) for kept in self._quiet_kept)) for p in parts]
        self.timeline.set_quiet(self._quiet, limit)
        self.quiet_bar.show_found(self._quiet, sounds.progress(self.state), self._quiet_here())

    def _quiet_here(self):
        return next((q for q in self._quiet if q[0].start - EPS <= self.here < q[0].end - EPS), None)

    def go_quiet(self, direction):
        starts = [q.start for q, _ in self._quiet if (q.start - self.here) * direction > 0.02]
        if starts:
            self.go(min(starts) if direction > 0 else max(starts))

    def keep_quiet(self, keep):
        here = self._quiet_here()
        if here:
            part = here[0]
            self._quiet_kept = {k for k in self._quiet_kept if not part.has(*k)}
            if keep:
                self._quiet_kept.add((part.path, part.source_start + part.duration / 2))
            self._find_quiet()

    def remove_quiet(self):
        parts = [(p.start, p.end) for p, remove in self._quiet if remove]
        if not parts:
            return
        here, length = self.here, sum(b - a for a, b in parts)
        before = sum(min(b, here) - a for a, b in parts if a < here)
        self.timeline.set_marks(None, None)
        self.timeline.select(None)
        self.close_quiet()
        self.edit(self.state.remove_ranges(parts), here - before)
        self.say(f"Removed {len(parts)} quiet part{'' if len(parts) == 1 else 's'}, "
                 f"{timecode(length, 0)} in all. Ctrl+Z brings them back.")

    def _clip_menu(self, where):
        menu = QMenu(self)
        menu.addActions([self.a_split, self.a_remove, self.a_keep, self.a_clip, self.a_duplicate])
        menu.addSeparator()
        menu.addActions([self.a_sound, self.a_mute])
        i = self.timeline.selected
        if i is not None:
            clip = self.state.clips[i]
            if len(clip.source.audio) > 1:
                tracks = menu.addMenu("Audio track")
                for n, track in enumerate(clip.source.audio):
                    parts = [track.language if track.language != "und" else "", track.title,
                             track.codec.upper(), f"{track.channels} channels"]
                    a = tracks.addAction(f"{n + 1}: " + ", ".join(filter(None, parts)))
                    a.setCheckable(True)
                    a.setChecked(n == clip.audio)
                    a.triggered.connect(lambda _, n=n: self.edit(
                        self.state.use_audio(clip.source.path, n), self.here))
        menu.addSeparator()
        menu.addActions([self.a_add_here, self.a_in, self.a_out, self.a_unmark])
        menu.exec(where)

    # --- adding files ---

    def _folder(self, kind="media"):
        return QSettings().value(f"folder/{kind}", "")

    def _remember_folder(self, path, kind="media"):
        QSettings().setValue(f"folder/{kind}", os.path.dirname(path))

    def add_videos(self, at=None):
        paths, _ = QFileDialog.getOpenFileNames(self, "Add videos", self._folder(),
                                                _filter("Videos", VIDEO))
        self.add_files(paths, at=at)

    def add_videos_here(self):
        self.player.pause()
        self.add_videos(self._cut_point())

    def add_music(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Add music", self._folder("music"),
                                                _filter("Music", MUSIC + VIDEO))
        self.add_files(paths, as_music=True)

    def add_files(self, paths, as_music=False, at=None):
        """Add videos and songs. Videos go to timeline time `at`, or to the end."""
        if not paths:
            return
        self._remember_folder(paths[0], "music" if as_music else "media")
        self.busy += 1
        self.say(f"Reading {os.path.basename(paths[0])}…" if len(paths) == 1
                 else f"Reading {len(paths)} files…", 600)

        def work(_):
            found, problems = [], []
            for path in paths:
                try:
                    found.append(ffmpeg.probe(path))
                except ffmpeg.MediaError as e:
                    problems.append(str(e))
            return found, problems
        Job(work, lambda result, error: self._add_sources(result, error, as_music, at)).start()

    def _add_sources(self, result, error, as_music, at):
        self.busy -= 1
        self.statusBar().clearMessage()
        found, problems = result or ([], [str(error)])
        clips, songs = [], []
        for s in found:
            if s.has_video and not as_music:
                preferred = next((n for n, a in enumerate(s.audio) if a.default), 0)
                clips.append(Clip(s, 0.0, s.duration, preferred))
            elif s.audio:
                songs.append(Song(s.path, s.duration))
            else:
                problems.append(f"“{s.name}” has no sound.")
        if clips or songs:
            first = not self.state.clips
            if clips and at is not None and not first:
                at = min(at, self.state.duration)
                state = self.state.insert(clips, at)
            else:
                state, at = self.state.add(clips), 0.0 if first else None
            self.edit(replace(state, songs=state.songs + tuple(songs)), at)
            if any("mpegts" in c.source.container for c in clips):
                self.say("Jumping around in .ts files is approximate here, but exports cut exactly "
                         "at the times shown.", 15)
        if problems:
            QMessageBox.warning(self, "MoviMax", "\n".join(problems))

    def dragEnterEvent(self, event):
        if any(u.isLocalFile() for u in event.mimeData().urls()):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()

    def dropEvent(self, event):
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        # Let the file manager finish its side before any dialog opens
        QTimer.singleShot(0, lambda: self.open_paths(paths))

    def open_paths(self, paths):
        """Files from a drop or the command line: a project, videos or music."""
        projects = [p for p in paths if p.lower().endswith(".movimax")]
        if projects:
            self.open_project(projects[0])
        else:
            self.add_files([p for p in paths if os.path.isfile(p)])

    # --- projects ---

    def _ok_to_leave(self):
        """Offer to save. False means the user wants to stay."""
        state = self.state
        if state in (self.saved_state, self.exported_state) or not (state.clips or state.songs):
            return True
        Button = QMessageBox.StandardButton
        answer = QMessageBox.question(
            self, "MoviMax", "Save this project first, so you can carry on with it later?",
            Button.Save | Button.Discard | Button.Cancel, Button.Save)
        return self.save() if answer == Button.Save else answer == Button.Discard

    def _keep_safe(self):
        """Keep a copy of what isn't saved, in case the program or computer stops."""
        if self.state == self.saved_state or not (self.state.clips or self.state.songs):
            self.safety.discard()
            return
        try:
            self.safety.keep(self.state, self.project_path)
        except OSError as e:
            self.say(f"Couldn't keep a safety copy of this edit: {e}")

    def offer_recovery(self):
        """After a crash: offer the edit that wasn't saved."""
        for copy in left_behind():
            if self.safety.exists:          # one at a time; the others can wait
                copy.release()
                continue
            name = os.path.basename(copy.project) if copy.project else "a new project"
            box = QMessageBox(QMessageBox.Icon.Question, "MoviMax", "MoviMax didn't close properly. "
                              "Do you want to carry on with the edit you hadn't saved?", parent=self)
            box.setInformativeText(f"It is {name}, last changed on {copy.time:%d %B at %H:%M}.")
            yes = box.addButton("Carry on", QMessageBox.ButtonRole.AcceptRole)
            no = box.addButton("Throw it away", QMessageBox.ButtonRole.DestructiveRole)
            box.setEscapeButton(box.addButton("Ask me later", QMessageBox.ButtonRole.RejectRole))
            box.setDefaultButton(yes)
            box.exec()
            if box.clickedButton() is no:
                copy.discard()
            elif box.clickedButton() is not yes or not self._recover(copy):
                copy.release()

    def _recover(self, copy):
        state = self._load(copy.path)
        if state is None:
            return False
        self._start_with(state, copy.project)
        self.saved_state = None             # it isn't in the project file yet
        self.safety = copy
        self._update_actions()
        return True

    def _start_with(self, state, path):
        self.player.pause()
        self._safety_timer.stop()
        self.safety.discard()
        self._quiet_kept.clear()
        self.quiet_bar.hide()
        self.history = History(state)
        self.project_path, self.saved_state, self.exported_state = path, state, None
        self.timeline.selected = None
        self.timeline.set_marks(None, None)
        self.timeline.fit()
        self.refresh(0.0)

    def new_project(self):
        if self._ok_to_leave():
            self._start_with(State(), None)

    def open_project(self, path=None):
        if not self._ok_to_leave():
            return
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, "Open project", self._folder("project"),
                                                  PROJECT_FILTER)
            if not path:
                return
        state = self._load(path)
        if state is not None:
            self._remember_folder(path, "project")
            self._start_with(state, path)

    def _load(self, path):
        """The State in a project file, or None after saying what is wrong."""
        def find(missing):
            name = os.path.basename(missing.replace("\\", "/"))
            QMessageBox.information(self, "MoviMax", f"“{name}” has moved. Please show me where "
                                    "it is now, or cancel to leave it out.")
            return QFileDialog.getOpenFileName(self, f"Find {name}", os.path.dirname(path))[0]
        try:
            return load_project(path, ffmpeg.probe, find)
        except (OSError, ProjectError, ffmpeg.MediaError) as e:
            QMessageBox.warning(self, "MoviMax", f"Couldn't open the project.\n{e}")
            return None

    def save(self):
        return self._save_to(self.project_path) if self.project_path else self.save_as()

    def save_as(self):
        start = self.project_path or os.path.join(self._folder("project"), "Untitled.movimax")
        path, _ = QFileDialog.getSaveFileName(self, "Save project", start, PROJECT_FILTER)
        if not path:
            return False
        if not path.lower().endswith(".movimax"):
            path += ".movimax"
        return self._save_to(path)

    def _save_to(self, path):
        try:
            save_project(self.state, path)
        except OSError as e:
            QMessageBox.warning(self, "MoviMax", f"Couldn't save the project.\n{e}")
            return False
        self._remember_folder(path, "project")
        self.project_path, self.saved_state = path, self.state
        self._safety_timer.stop()
        self.safety.discard()
        self._update_actions()
        self.say("Project saved.")
        return True

    # --- exporting ---

    def _suggest(self, state, word):
        source = state.clips[0].source.path
        base = os.path.splitext(os.path.basename(self.project_path or source))[0]
        folder = self._folder("export") or os.path.dirname(source)
        n, path = 1, os.path.join(folder, f"{base} {word}.mp4")
        while os.path.exists(path):
            n += 1
            path = os.path.join(folder, f"{base} {word} {n}.mp4")
        return path

    def export(self):
        if self._run_export(ExportDialog(self, self.state, self._suggest(self.state, "edit"))):
            self.exported_state = self.state

    def export_part(self):
        span = self.timeline.marked
        if span is None:
            i = self.timeline.selected
            if i is None:
                return
            start = self.state.starts()[i]
            span = start, start + self.state.clips[i].duration
        part = self.state.keep_range(*span)
        if part.clips:
            self._run_export(ExportDialog(self, part, self._suggest(part, "clip"), span[0], True))

    def _run_export(self, dialog):
        self.player.pause()
        dialog.exec()
        path = dialog.result_path
        if not path:
            return False
        self._remember_folder(path, "export")
        box = QMessageBox(QMessageBox.Icon.Information, "MoviMax",
                          f"Saved “{os.path.basename(path)}”.", parent=self)
        play = box.addButton("Play it", QMessageBox.ButtonRole.ActionRole)
        folder = box.addButton("Show in folder", QMessageBox.ButtonRole.ActionRole)
        box.setDefaultButton(box.addButton(QMessageBox.StandardButton.Close))
        box.exec()
        if box.clickedButton() is play:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        elif box.clickedButton() is folder:
            show_in_folder(path)
        return True

    # --- the rest ---

    def about(self):
        QMessageBox.about(self, "About MoviMax",
                          f"<b>MoviMax {__version__}</b><p>Cut, join and add music to videos."
                          "<p>Uses FFmpeg and Qt.")

    def closeEvent(self, event):
        if not self._ok_to_leave():
            event.ignore()
            return
        settings = QSettings()
        settings.setValue("geometry", self.saveGeometry())
        settings.setValue("volume", self.volume.value())
        self._safety_timer.stop()
        self._seek_timer.stop()         # or it would open the video again
        self.safety.discard()
        self.player.shut_down()
        self.timeline.thumbs.shut_down()
        self.timeline.sounds.shut_down()

        event.accept()
