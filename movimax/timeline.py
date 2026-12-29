"""The timeline: a ruler, the clips with thumbnails and sound, and the soundtrack."""

import math

from PyQt6.QtCore import (QLineF, QObject, QPointF, QRect, QRectF, QRunnable, Qt, QThreadPool,
                          pyqtSignal)
from PyQt6.QtGui import QColor, QImage, QPainter, QPen, QPixmap, QPolygonF
from PyQt6.QtWidgets import QAbstractScrollArea, QFrame

from . import ffmpeg
from .ffmpeg import LEVELS_PER_SECOND
from .project import State
from .sound import Sounds

RULER, CLIP, MUSIC, GAP = 26, 112, 26, 6
WAVE = 28               # height of the waveform, at the bottom of a clip
THUMB = CLIP - WAVE - 20    # thumbnail height; the clip's name goes above
EDGE = 6                # how near to a clip's edge counts as grabbing it
STEPS = (0.04, 0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600)

BACK = QColor(30, 30, 30)
RULER_BACK = QColor(38, 38, 38)
TEXT = QColor(215, 215, 215)
FAINT = QColor(120, 120, 120)
CLIP_COLOURS = (QColor(52, 84, 122), QColor(64, 98, 82))
SELECTED = QColor(255, 200, 80)
MARK = QColor(90, 170, 255)
PLAYHEAD = QColor(255, 85, 85)
MUSIC_COLOUR = QColor(110, 78, 130)
WAVE_BACK = QColor(24, 30, 38)
WAVE_COLOUR = QColor(140, 190, 235)
MUTED_COLOUR = QColor(85, 90, 98)
QUIET = QColor(255, 140, 60)


def timecode(t, decimals=2):
    units = 10 ** decimals
    total = round(max(0.0, t) * units)
    s, part = divmod(total, units)
    text = f"{s // 60 % 60:02d}:{s % 60:02d}"
    if s >= 3600:
        text = f"{s // 3600}:{text}"
    return f"{text}.{part:0{decimals}d}" if decimals else text


class _ThumbTask(QRunnable):
    def __init__(self, owner, source, t):
        super().__init__()
        self.owner, self.source, self.t = owner, source, t

    def run(self):
        image = QImage()
        try:
            image.loadFromData(ffmpeg.thumbnail(self.source, self.t, THUMB))
        except ffmpeg.MediaError:
            pass
        try:
            self.owner.made.emit(self.source.path, self.t, image)
        except RuntimeError:
            pass        # the app closed meanwhile


class Thumbnails(QObject):
    made = pyqtSignal(str, float, QImage)
    changed = pyqtSignal()

    def __init__(self, parent):
        super().__init__(parent)
        self._done = {}         # path -> {time: pixmap}
        self._waiting = {}      # (path, time) -> task
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(3)
        self._priority = 0
        self.made.connect(self._made)

    def get(self, source, t):
        """The thumbnail at time t, or the nearest one so far while it is made."""
        done = self._done.setdefault(source.path, {})
        if t in done:
            return done[t]
        key = (source.path, t)
        if key not in self._waiting:
            task = _ThumbTask(self, source, t)
            task.setAutoDelete(False)
            self._waiting[key] = task
            self._priority += 1         # newest first: that's what is on screen now
            self._pool.start(task, self._priority)
        return done[min(done, key=lambda other: abs(other - t))] if done else None

    def _made(self, path, t, image):
        self._waiting.pop((path, t), None)
        done = self._done.setdefault(path, {})
        if len(done) > 600:
            done.clear()
        done[t] = QPixmap.fromImage(image)
        self.changed.emit()

    def forget_waiting(self):
        """Drop requests that haven't started (they've scrolled out of sight)."""
        for key, task in list(self._waiting.items()):
            if self._pool.tryTake(task):
                del self._waiting[key]

    def shut_down(self):
        self._pool.clear()
        self._pool.waitForDone(5000)


class Timeline(QAbstractScrollArea):
    seek = pyqtSignal(float)
    selected_changed = pyqtSignal()
    marks_changed = pyqtSignal()
    edited = pyqtSignal(object, float)      # new State, where to put the playhead
    peek = pyqtSignal(object, float)        # clip, source time to show while trimming
    menu = pyqtSignal(object)               # global position of a right click

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedHeight(RULER + GAP + CLIP + GAP + MUSIC + GAP
                            + self.horizontalScrollBar().sizeHint().height())
        self.viewport().setMouseTracking(True)
        self.state = State()
        self.position = 0.0
        self.selected = None        # clip index
        self.mark_in = self.mark_out = None
        self.scale = 0.0            # pixels per second; 0 fits everything
        self._drag = None           # (kind, details...)
        self._press_x = 0
        self._ghost = None          # clip being trimmed, as it would become
        self._drop_gap = None
        self.quiet = []             # (QuietPart, whether it is to be removed)
        self.quiet_limit = None     # the level drawn as a line while looking for them
        self.thumbs = Thumbnails(self)
        self.thumbs.changed.connect(self.viewport().update)
        self.sounds = Sounds(self)
        self.sounds.changed.connect(self.viewport().update)
        self.horizontalScrollBar().valueChanged.connect(self._scrolled)

    # --- what it shows ---

    def set_state(self, state):
        self.state = state
        if self.selected is not None and self.selected >= len(state.clips):
            self.selected = None
        if self.mark_out is not None and self.mark_out > state.duration + 0.001:
            self.mark_in = self.mark_out = None
        self._layout()
        self.selected_changed.emit()
        self.marks_changed.emit()

    def set_position(self, t, follow=False):
        old, self.position = self._x(self.position), t
        x = self._x(t)
        width = self.viewport().width()
        if follow and self.scale and not 0 <= x <= width - 20:
            self.horizontalScrollBar().setValue(int(t * self.pps - width * 0.1))
            return
        for at in (old, x):
            self.viewport().update(QRect(int(at) - 8, 0, 17, self.viewport().height()))

    @property
    def marked(self):
        """The marked (start, end), or None."""
        if self.mark_in is None or self.mark_out is None:
            return None
        return self.mark_in, self.mark_out

    def set_marks(self, start, end):
        if start is not None and end is not None and end - start < 0.001:
            end = None
        self.mark_in, self.mark_out = start, end
        self.viewport().update()
        self.marks_changed.emit()

    def set_quiet(self, parts, limit):
        self.quiet, self.quiet_limit = parts, limit
        self.viewport().update()

    def select(self, i):
        if i != self.selected:
            self.selected = i
            self.viewport().update()
            self.selected_changed.emit()

    # --- zoom and scrolling ---

    @property
    def fit_scale(self):
        return max(1, self.viewport().width() - 24) / max(0.1, self.state.duration)

    @property
    def pps(self):
        return self.scale or self.fit_scale

    def _x(self, t):
        return 10 + t * self.pps - self.horizontalScrollBar().value()

    def _t(self, x):
        t = (x - 10 + self.horizontalScrollBar().value()) / self.pps
        return max(0.0, min(self.state.duration, t))

    def zoom(self, factor, x=None):
        """Zoom around x (a viewport position), or around the playhead."""
        if not self.state.clips:
            return
        if x is None:
            x = self._x(self.position)
            if not 0 <= x <= self.viewport().width():
                x = self.viewport().width() / 2
        t = self._t(x)
        fit = self.fit_scale
        scale = min(max(400.0, fit), self.pps * factor)
        self.scale = 0.0 if scale <= fit * 1.001 else scale
        self._layout()
        self.horizontalScrollBar().setValue(int(10 + t * self.pps - x))

    def fit(self):
        self.scale = 0.0
        self._layout()

    def _layout(self):
        if self.scale and self.scale <= self.fit_scale:
            self.scale = 0.0
        width = self.viewport().width()
        bar = self.horizontalScrollBar()
        bar.setPageStep(width)
        bar.setSingleStep(40)
        bar.setRange(0, max(0, int(self.state.duration * self.pps) + 24 - width)
                     if self.scale else 0)
        self._scrolled()

    def _scrolled(self):
        self.thumbs.forget_waiting()
        self.viewport().update()

    def resizeEvent(self, event):
        self._layout()

    def wheelEvent(self, event):
        delta = event.angleDelta().y() or event.angleDelta().x()
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom(1.25 ** (delta / 120), event.position().x())
        else:
            bar = self.horizontalScrollBar()
            bar.setValue(bar.value() - delta)

    # --- painting ---

    def paintEvent(self, event):
        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(event.rect(), BACK)
        p.fillRect(0, 0, self.viewport().width(), RULER, RULER_BACK)
        if not self.state.clips:
            return
        small = self.font()
        small.setPointSizeF(max(7.0, small.pointSizeF() - 1))
        p.setFont(small)
        self._paint_ruler(p)
        for i, (clip, start) in enumerate(zip(self.state.clips, self.state.starts())):
            if self._ghost and self._drag and self._drag[1] == i:
                left = start if self._drag[0] == "trim_end" else start + clip.duration - self._ghost.duration
                self._paint_clip(p, i, self._ghost, left, event.rect())
            else:
                self._paint_clip(p, i, clip, start, event.rect())
        self._paint_music(p)
        self._paint_quiet(p)
        self._paint_marks(p)
        if self._drop_gap is not None:
            starts = [*self.state.starts(), self.state.duration]
            p.setPen(QPen(SELECTED, 4))
            x = self._x(starts[self._drop_gap])
            p.drawLine(QPointF(x, RULER), QPointF(x, RULER + GAP * 2 + CLIP))
        x = self._x(self.position)
        p.setPen(QPen(PLAYHEAD, 1.6))
        p.drawLine(QPointF(x, 4), QPointF(x, self.viewport().height()))
        p.setBrush(PLAYHEAD)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(QPolygonF([QPointF(x - 6, 2), QPointF(x + 6, 2), QPointF(x, 12)]))

    def _paint_ruler(self, p):
        step = next((s for s in STEPS if s * self.pps >= 80), 7200)
        decimals = 0 if step >= 1 else 2
        n = math.floor(self._t(0) / step)
        end = self._t(self.viewport().width())
        while n * step <= end + 0.001:
            x = self._x(n * step)
            p.setPen(FAINT)
            p.drawLine(QPointF(x, RULER - 7), QPointF(x, RULER))
            for k in range(1, 5):
                minor = x + k * step * self.pps / 5
                p.drawLine(QPointF(minor, RULER - 3), QPointF(minor, RULER))
            p.setPen(TEXT)
            p.drawText(QPointF(x + 4, RULER - 9), timecode(n * step, decimals))
            n += 1

    def _paint_clip(self, p, i, clip, start, area):
        x0, x1 = self._x(start), self._x(start + clip.duration)
        width = self.viewport().width()
        if x1 < 0 or x0 > width:
            return
        box = QRectF(x0 + 0.5, RULER + GAP, max(2.0, x1 - x0 - 1), CLIP)
        p.save()
        p.fillRect(box, CLIP_COLOURS[i % 2])
        p.setClipRect(box)
        source = clip.source
        tile = THUMB * source.width / source.height
        if box.width() > 6:
            # Round times to a step that suits the zoom, so scrolling and small
            # zooms reuse thumbnails instead of making new ones
            step = 2.0 ** math.floor(math.log2(max(0.05, tile / self.pps)))
            k = max(0, math.floor(-x0 / tile))
            while x0 + k * tile < min(x1, width):
                left = x0 + k * tile
                middle = clip.start + min((left + tile / 2 - x0) / self.pps, clip.duration)
                pixmap = self.thumbs.get(source, math.floor(middle / step) * step)
                if pixmap and not pixmap.isNull():
                    p.drawPixmap(QRectF(left, box.top() + 18, tile, THUMB), pixmap,
                                 QRectF(pixmap.rect()))
                k += 1
        self._paint_wave(p, clip, x0, box, area)
        if box.width() > 40:
            p.setPen(TEXT)
            sound = "muted" if clip.muted else f"volume {clip.volume:.0%}" if clip.volume < 1 else ""
            label = "  ·  ".join(filter(None, (source.name, timecode(clip.duration, 1), sound)))
            title = QRectF(max(x0, 0) + 6, box.top(), min(x1, width) - max(x0, 0) - 10, 18)
            p.drawText(title, Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(label, Qt.TextElideMode.ElideMiddle,
                                                  int(title.width())))
        p.restore()
        if i == self.selected:
            p.setPen(QPen(SELECTED, 2.4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(box.adjusted(1, 1, -1, -1))

    def _paint_wave(self, p, clip, x0, box, area):
        """How loud the clip is, for the part of it that is being redrawn."""
        floor = box.bottom()
        p.fillRect(QRectF(box.left(), floor - WAVE, box.width(), WAVE), WAVE_BACK)
        levels, _ = self.sounds.of(clip)
        # Shown as loud as it will be. Levels follow the cube root of the sound
        height = (WAVE - 2) / 255 * clip.volume ** (1 / 3)
        per_pixel = LEVELS_PER_SECOND / self.pps
        first = clip.start * LEVELS_PER_SECOND
        lines = []
        for x in range(max(int(box.left()), area.left()),
                       min(math.ceil(box.right()), area.right() + 1)):
            at = max(0, int(first + (x - x0) * per_pixel))
            loudest = max(levels[at:max(at + 1, int(first + (x + 1 - x0) * per_pixel))], default=0)
            if loudest * height >= 0.5:
                lines.append(QLineF(x + 0.5, floor, x + 0.5, floor - loudest * height))
        p.setPen(QPen(MUTED_COLOUR if clip.muted else WAVE_COLOUR, 1))
        p.drawLines(lines)
        if self.quiet_limit is not None and clip.source.audio:
            y = floor - self.quiet_limit * height
            p.setPen(QPen(QUIET, 1, Qt.PenStyle.DotLine))
            p.drawLine(QPointF(box.left(), y), QPointF(box.right(), y))

    def _paint_quiet(self, p):
        width = self.viewport().width()
        shade = QColor(QUIET)
        shade.setAlpha(95)
        for part, remove in self.quiet:
            x0, x1 = self._x(part.start), self._x(part.end)
            if x1 < 0 or x0 > width:
                continue
            box = QRectF(x0, RULER + GAP, max(1.0, x1 - x0), CLIP)
            if remove:
                p.fillRect(box, shade)
            elif box.width() > 3:
                p.setPen(QPen(QUIET, 1, Qt.PenStyle.DashLine))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRect(box.adjusted(0.5, 0.5, -0.5, -0.5))

    def _paint_music(self, p):
        top = RULER + GAP + CLIP + GAP
        songs, end = self.state.songs, self.state.music_end()
        if not songs or self.state.music_length <= 0:
            return
        width = self.viewport().width()
        t, i = 0.0, 0
        while t < end - 0.001 and self._x(t) < width:
            song = songs[i % len(songs)]
            stop = min(end, t + song.duration)
            x0, x1 = self._x(t), self._x(stop)
            if x1 > 0 and x1 - x0 > 0.5:
                box = QRectF(x0 + 0.5, top, max(1.0, x1 - x0 - 1), MUSIC)
                p.fillRect(box, MUSIC_COLOUR)
                if box.width() > 40:
                    p.setPen(TEXT)
                    area = QRectF(max(x0, 0) + 6, top, min(x1, width) - max(x0, 0) - 10, MUSIC)
                    p.drawText(area, Qt.AlignmentFlag.AlignVCenter,
                               p.fontMetrics().elidedText("♪ " + song.name,
                                                          Qt.TextElideMode.ElideRight,
                                                          int(area.width())))
            t, i = stop, i + 1

    def _paint_marks(self, p):
        height = RULER + GAP * 2 + CLIP
        if self.marked:
            x0, x1 = map(self._x, self.marked)
            shade = QColor(MARK)
            shade.setAlpha(80)
            p.fillRect(QRectF(x0, 0, x1 - x0, height), shade)
        for t, side in ((self.mark_in, 1), (self.mark_out, -1)):
            if t is not None:
                x = self._x(t)
                p.setPen(QPen(MARK, 2))
                p.drawLine(QPointF(x, 0), QPointF(x, height))
                p.setBrush(MARK)
                p.drawPolygon(QPolygonF([QPointF(x, 1), QPointF(x + 9 * side, 1),
                                         QPointF(x + 9 * side, 13), QPointF(x, 13)]))

    # --- mouse ---

    def _hit(self, pos):
        """What is under the mouse: (kind, clip index)."""
        x, y = pos.x(), pos.y()
        if y < RULER:
            for t, side, kind in ((self.mark_in, 1, "mark_in"), (self.mark_out, -1, "mark_out")):
                if t is not None and -4 <= (x - self._x(t)) * side <= 12:
                    return kind, None
            return "scrub", None
        if not RULER + GAP <= y <= RULER + GAP + CLIP:
            return "scrub", None
        for i, (clip, start) in enumerate(zip(self.state.clips, self.state.starts())):
            x0, x1 = self._x(start), self._x(start + clip.duration)
            if x0 <= x < x1:
                if x1 - x0 > 30:
                    if x - x0 < EDGE:
                        return "trim_start", i
                    if x1 - x < EDGE:
                        return "trim_end", i
                return "clip", i
        return "scrub", None

    def mousePressEvent(self, event):
        if not self.state.clips:
            return
        pos = event.position()
        t = self.state.snap(self._t(pos.x()))
        kind, i = self._hit(pos)
        if event.button() == Qt.MouseButton.RightButton:
            if i is not None:
                self.select(i)
            self.menu.emit(event.globalPosition().toPoint())
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self._press_x = pos.x()
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self._drag = ("mark", t)
            return
        self._drag = (kind, i)
        self.select(i)
        if kind in ("scrub", "clip"):
            self.seek.emit(t)

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self._drag is None:
            kind = self._hit(pos)[0] if self.state.clips else "scrub"
            self.viewport().setCursor(
                Qt.CursorShape.SizeHorCursor if kind not in ("scrub", "clip")
                else Qt.CursorShape.ArrowCursor)
            return
        kind, i = self._drag
        t = self.state.snap(self._t(pos.x()))
        if kind == "mark":
            self.set_marks(min(i, t), max(i, t))
        elif kind == "mark_in":
            self.set_marks(t if self.mark_out is None else min(t, self.mark_out - 0.04),
                           self.mark_out)
        elif kind == "mark_out":
            self.set_marks(self.mark_in, max(t, (self.mark_in or 0) + 0.04))
        elif kind == "scrub" or (kind == "clip" and len(self.state.clips) == 1):
            self.seek.emit(t)
        elif kind == "clip":
            if self._drop_gap is not None or abs(pos.x() - self._press_x) > 10:
                self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
                gap = 0
                for n, (clip, start) in enumerate(zip(self.state.clips, self.state.starts())):
                    if pos.x() > self._x(start + clip.duration / 2):
                        gap = n + 1
                self._drop_gap = gap
                self.viewport().update()
        else:
            self._trim(kind, i, (pos.x() - self._press_x) / self.pps)

    def _trim(self, kind, i, change):
        clip = self.state.clips[i]
        if kind == "trim_start":
            self._ghost = self.state.trim_clip(i, start=clip.start + change).clips[i]
            self.peek.emit(self._ghost, self._ghost.start)
        else:
            self._ghost = self.state.trim_clip(i, end=clip.end + change).clips[i]
            self.peek.emit(self._ghost, self._ghost.end - 1 / float(clip.source.fps))
        self.viewport().update()

    def mouseReleaseEvent(self, event):
        if self._drag is None or event.button() != Qt.MouseButton.LeftButton:
            return
        (kind, i), ghost, gap = self._drag, self._ghost, self._drop_gap
        self._drag = self._ghost = self._drop_gap = None
        self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        self.viewport().update()
        if ghost is not None and ghost != self.state.clips[i]:
            clips = self.state.clips
            state = self.state.remove_clip(i).add([ghost], i)
            start = self.state.starts()[i]
            self.edited.emit(state, start if kind == "trim_start"
                             else max(0.0, start + ghost.duration - 1 / float(clips[i].source.fps)))
        elif gap is not None:
            state = self.state.move_clip(i, gap)
            if state != self.state:
                self.selected = gap - 1 if gap > i else gap
                self.edited.emit(state, state.starts()[self.selected])
        elif kind.startswith("trim"):       # just a click near an edge
            self.seek.emit(self.state.snap(self._t(event.position().x())))
