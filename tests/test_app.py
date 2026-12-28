"""Drives the real window without a screen."""

import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QPointF, QSettings, Qt
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])
app.setOrganizationName("MoviMaxTest")
app.setApplicationName("MoviMaxTest")

from movimax import ffmpeg
from movimax.dialogs import ExportDialog
from movimax.project import Clip, Song, State
from movimax.window import Window
from tests import media


def wait(until, seconds=8):
    end = time.monotonic() + seconds
    while not until():
        if time.monotonic() > end:
            raise AssertionError("waited too long")
        app.processEvents()
        time.sleep(0.002)


def settle(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.002)


class App(unittest.TestCase):
    def setUp(self):
        self.movie = ffmpeg.probe(media.movie())
        self.w = Window()
        self.w.show()
        self.w.volume.setValue(0)
        self.addCleanup(self._close)

    def _close(self):
        self.w.saved_state = self.w.state
        self.w.close()
        QSettings().clear()

    def load(self, *spans, songs=()):
        self.w._start_with(State(tuple(Clip(self.movie, *s) for s in spans), songs), None)
        wait(lambda: self.w.player.deck._shown is not None)

    def shown(self):
        """Source time of the frame on screen, checked against the picture."""
        deck = self.w.player.deck
        image = deck.view.videoSink().videoFrame().toImage()
        luma = image.pixelColor(4, 4).red() * 219 / 255 + 16
        self.assertAlmostEqual((luma - 30) / 2, round(deck._shown * 25) % 100, delta=1.5)
        return deck._shown

    def test_adding_files(self):
        self.w.add_files([self.movie.path, media.tone()])
        wait(lambda: self.w.busy == 0)
        self.assertEqual((len(self.w.state.clips), len(self.w.state.songs)), (1, 1))
        self.assertTrue(self.w.soundtrack.isVisible())

    def test_shows_the_exact_frame(self):
        self.load((0, 10))
        for t in (3.0, 7.96, 0.04, 9.96):
            self.w.go(t)
            settle(0.4)
            self.assertAlmostEqual(self.shown(), t, delta=0.005)
        self.w.step_frame(-1)
        self.w.step_frame(-1)
        settle(0.4)
        self.assertAlmostEqual(self.shown(), 9.88, delta=0.005)

    def test_plays_only_what_was_kept(self):
        """No removed frame may be seen, and cuts must not stall."""
        self.load((1, 2), (5, 6), (6, 7), (3, 4))
        settle(0.3)
        seen = []
        player = self.w.player
        for deck in player.decks:
            deck.frame.connect(lambda d=deck: d is player.deck and d._shown is not None and seen.append(d._shown))
        started = time.monotonic()
        player.play()
        wait(lambda: not player.playing, 10)
        self.assertLess(time.monotonic() - started, 5.0)
        self.assertAlmostEqual(player.position, 4.0, places=3)
        # The frame that triggers a cut arrives an instant before the switch
        stray = [t for t in seen if not (0.99 <= t <= 2.05 or 4.99 <= t <= 7.05 or 2.99 <= t <= 4.05)]
        self.assertEqual(stray, [])
        self.assertGreater(len({round(t * 25) for t in seen}), 80)
        settle(0.4)
        self.assertAlmostEqual(self.shown(), 3.96, delta=0.005)     # rests on the last frame

    def test_music_plays_along(self):
        self.load((0, 10), songs=(Song(media.tone(), 3),))
        self.w.go(4)
        settle(0.2)
        self.w.player.play()
        settle(1.2)
        expected = self.w.state.song_at(self.w.player.position)[1]
        self.assertAlmostEqual(self.w.player.music.position() / 1000, expected, delta=0.4)
        self.w.player.pause()
        self.w.edit(State(self.w.state.clips))
        self.assertTrue(self.w.player.music.source().isEmpty())     # the file isn't kept open

    def test_cutting_out_a_part(self):
        self.load((0, 10))
        w = self.w
        w.go(2)
        w.a_in.trigger()
        self.assertFalse(w.a_remove.isEnabled())
        w.go(5)
        w.a_out.trigger()
        w.a_remove.trigger()
        self.assertEqual([(c.start, c.end) for c in w.state.clips], [(0, 2), (5, 10)])
        self.assertAlmostEqual(w.player.position, 2)
        settle(0.4)
        self.assertAlmostEqual(self.shown(), 5, delta=0.005)
        w.a_undo.trigger()
        self.assertEqual(len(w.state.clips), 1)
        w.a_redo.trigger()
        self.assertEqual(len(w.state.clips), 2)

    def test_split_and_remove_the_clip(self):
        self.load((0, 10))
        self.w.go(4)
        self.w.a_split.trigger()
        self.assertEqual(self.w.timeline.selected, 1)
        self.w.a_remove.trigger()
        self.assertEqual([(c.start, c.end) for c in self.w.state.clips], [(0, 4)])
        self.w.timeline.select(0)
        self.w.a_remove.trigger()
        self.assertEqual(self.w.state.clips, ())
        self.assertIs(self.w.player.view.currentWidget(), self.w.hint)

    def mouse(self, *points, modifiers=Qt.KeyboardModifier.NoModifier):
        port = self.w.timeline.viewport()
        kinds = [QEvent.Type.MouseButtonPress] + [QEvent.Type.MouseMove] * (len(points) - 1)
        for kind, at in [*zip(kinds, points), (QEvent.Type.MouseButtonRelease, points[-1])]:
            at = QPointF(*at)
            app.sendEvent(port, QMouseEvent(kind, at, QPointF(port.mapToGlobal(at)),
                                            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                            modifiers))

    def test_mouse_on_the_timeline(self):
        self.load((0, 2), (4, 6), (7, 10))
        t = self.w.timeline
        x = t._x
        self.mouse((x(5), 70), (x(3), 70), (x(0.5), 70))            # drag the last clip first
        self.assertEqual([c.start for c in self.w.state.clips], [7, 0, 4])
        self.mouse((x(7) - 2, 70), (x(6.5), 70), (x(6) - 2, 70))    # shorten the end
        self.assertAlmostEqual(self.w.state.clips[2].end, 5, delta=0.05)
        self.mouse((x(1), 70), (x(4), 70), modifiers=Qt.KeyboardModifier.ShiftModifier)
        self.assertAlmostEqual(t.marked[0], 1, delta=0.05)
        self.assertAlmostEqual(t.marked[1], 4, delta=0.05)
        self.mouse((x(2), 10))
        self.assertAlmostEqual(self.w.here, 2, delta=0.05)
        t.zoom(8)
        self.w.timeline.grab()

    def test_export_dialog(self):
        self.load((0, 1), (4, 5))
        dialog = ExportDialog(self.w, self.w.state, "x")
        self.assertTrue(dialog.fast.isEnabled())
        path = os.path.join(media.FOLDER, "from dialog.mp4")
        dialog.begin(path)
        wait(lambda: dialog.result_path, 20)
        self.assertAlmostEqual(ffmpeg.probe(path).duration, 2, delta=0.1)

    def test_save_and_open(self):
        self.load((0, 1), (4, 5))
        state, path = self.w.state, os.path.join(media.FOLDER, "p.movimax")
        self.assertIn("Untitled", self.w.windowTitle())
        self.assertTrue(self.w._save_to(path))
        self.w._start_with(State(), None)
        self.w.open_paths([path])
        self.assertEqual(self.w.state, state)
        self.assertNotIn("*", self.w.windowTitle())


if __name__ == "__main__":
    unittest.main()
