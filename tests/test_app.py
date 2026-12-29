"""Drives the real window without a screen."""

import faulthandler
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6 import sip
from PyQt6.QtCore import QEvent, QPointF, QSettings, Qt, QThreadPool, QUrl
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])
app.setOrganizationName("MoviMaxTest")
app.setApplicationName("MoviMaxTest")

from movimax import ffmpeg, recovery
from movimax.dialogs import ExportDialog
from movimax.player import Player, Status
from movimax.project import Clip, Song, State
from movimax.window import Window
from tests import media

# Nothing of a test may end up in the real settings or data folder
QSettings.setDefaultFormat(QSettings.Format.IniFormat)
QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, media.FOLDER)
os.environ["MOVIMAX_DATA"] = os.path.join(media.FOLDER, "data")
# A video that was still being opened stays open until Qt gets round to it
media.let_go.append(app.processEvents)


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


def limit(test, seconds=90):
    """If a test freezes, say where, and stop."""
    faulthandler.dump_traceback_later(seconds, exit=True)
    test.addCleanup(faulthandler.cancel_dump_traceback_later)


class Closing(unittest.TestCase):
    def test_qt_never_waits_for_python(self):
        """If its audio thread does, closing a video can freeze the app."""
        limit(self)
        QThreadPool.globalInstance().waitForDone()
        for _ in range(4):
            player = Player()
            for media_player in (*(deck.media for deck in player.decks), player.music):
                media_player.audioOutput().setVolume(0)
                media_player.setSource(QUrl.fromLocalFile(media.movie()))
                wait(lambda: media_player.mediaStatus() == Status.LoadedMedia)
                media_player.play()
                settle(0.1)
                self.assertNotIn("no Python frame", self.threads_after(media_player.stop))
            player.shut_down()

    def threads_after(self, call):
        """Every thread that uses Python or waits for it, after a moment in
        which none but this one could have it."""
        interval = sys.getswitchinterval()
        with tempfile.TemporaryFile("w+") as file:
            sys.setswitchinterval(60)
            try:
                call()
                end = time.perf_counter() + 0.1
                while time.perf_counter() < end:
                    pass
                faulthandler.dump_traceback(file, all_threads=True)
            finally:
                sys.setswitchinterval(interval)
            file.seek(0)
            return file.read()


class App(unittest.TestCase):
    def setUp(self):
        limit(self)
        self.movie = ffmpeg.probe(media.movie())
        self.w = Window()
        self.w.show()
        self.w.volume.setValue(0)
        self.addCleanup(self._close)

    def _close(self):
        self.w.saved_state = self.w.state
        self.w.close()
        # Now, or Python does it at some odd moment, perhaps on another thread
        sip.delete(self.w)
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

    def spans(self):
        return [(round(c.start, 2), round(c.end, 2)) for c in self.w.state.clips]

    def test_quiet_parts(self):
        """The film is quiet during even seconds."""
        self.load((0, 10))
        w, bar = self.w, self.w.quiet_bar
        bar.shortest.setCurrentIndex(bar.shortest.findData(0.5))
        w.a_quiet.trigger()
        wait(lambda: bar.remove_all.isEnabled())
        self.assertEqual(len(w.timeline.quiet), 5)
        self.assertIn("5 parts", bar.found.text())
        self.assertTrue(bar.keep_this.isEnabled())      # the first starts at the playhead
        bar.next.click()
        self.assertAlmostEqual(w.here, 2.2, delta=0.05)
        bar.keep_this.click()
        self.assertEqual([remove for _, remove in w.timeline.quiet], [True, False, True, True, True])
        bar.level.setValue(bar.level.value() + 5)       # which it remembers
        self.assertIn("4 parts", bar.found.text())
        w.timeline.grab()
        w.go(5)
        self.assertFalse(bar.keep_this.isEnabled())
        bar.remove_all.click()
        self.assertTrue(bar.isHidden())
        self.assertEqual(len(w.state.clips), 4)
        self.assertAlmostEqual(w.state.duration, 10 - 0.8 - 3 * 0.6, delta=0.15)
        self.assertAlmostEqual(w.here, 5 - 0.8 - 0.6, delta=0.1)    # still the same picture
        w.a_undo.trigger()
        self.assertEqual(self.spans(), [(0, 10)])
        w.a_quiet.trigger()
        w.a_unmark.trigger()                            # Escape
        self.assertTrue(bar.isHidden())
        self.assertFalse(w.a_quiet.isChecked())

    def test_volume_of_a_clip(self):
        self.load((0, 4), (5, 9))
        w, player = self.w, self.w.player
        w.volume.setValue(100)
        w.mute.setChecked(False)
        player.set_volume(1.0)
        w.timeline.select(1)
        w.clip_sound.aboutToShow.emit()
        self.assertFalse(w.clip_sound.everywhere.isHidden())
        w.clip_sound.slider.setValue(40)
        self.assertEqual([c.gain for c in w.state.clips], [1, 0.4])
        self.assertAlmostEqual(player.deck.audio.volume(), 1.0)
        w.go(6)
        settle(0.2)
        self.assertAlmostEqual(player.deck.audio.volume(), 0.4, places=2)
        # Changing it while it plays must not make it jump
        player.play()
        settle(0.3)
        with mock.patch.object(player.deck.media, "setPosition") as moved:
            w.a_mute.trigger()
            self.assertEqual(player.deck.audio.volume(), 0)
            moved.assert_not_called()
        self.assertTrue(player.playing)
        player.pause()
        self.assertTrue(w.a_mute.isChecked())
        w.clip_sound.aboutToShow.emit()
        w.clip_sound.slider.setValue(50)                # brings the sound back
        self.assertEqual([c.gain for c in w.state.clips], [1, 0.5])
        w.clip_sound.everywhere.click()
        self.assertEqual([c.gain for c in w.state.clips], [0.5, 0.5])
        w.volume.setValue(0)

    def test_duplicate(self):
        self.load((0, 2), (4, 6))
        w = self.w
        w.timeline.select(0)
        w.a_duplicate.trigger()
        self.assertEqual(self.spans(), [(0, 2), (0, 2), (4, 6)])
        self.assertEqual(w.timeline.selected, 1)
        self.assertAlmostEqual(w.here, 2)
        w.a_undo.trigger()
        w.timeline.set_marks(1, 3)
        w.a_duplicate.trigger()
        self.assertEqual(self.spans(), [(0, 2), (4, 5), (1, 2), (4, 5), (5, 6)])

    def test_adding_at_the_playhead(self):
        self.load((0, 4))
        other = media.silent_portrait()
        with mock.patch("movimax.window.QFileDialog.getOpenFileNames", return_value=([other], "")):
            self.w.go(1)
            self.w.a_add_here.trigger()
            self.w.go(3)                                # it goes where the playhead was
            wait(lambda: self.w.busy == 0)
            self.assertEqual([c.source.name[0] for c in self.w.state.clips], ["m", "s", "m"])
            self.assertAlmostEqual(self.w.here, 1)
            self.w.a_add.trigger()
            wait(lambda: self.w.busy == 0)
            self.assertEqual([c.source.name[0] for c in self.w.state.clips], ["m", "s", "m", "s"])

    def test_carrying_on_after_a_crash(self):
        crash = f"""if True:
            import os, sys
            sys.path[:] = {sys.path!r}
            from tests import test_app, media
            os.environ["MOVIMAX_DATA"] = {os.environ["MOVIMAX_DATA"]!r}
            w = test_app.Window()
            source = test_app.ffmpeg.probe({self.movie.path!r})
            w._start_with(test_app.State((test_app.Clip(source, 0, 10),)), "D:/my film.movimax")
            w.edit(w.state.remove_range(2, 5))
            test_app.wait(lambda: w.safety.exists)
            print("ready", media.FOLDER, flush=True)
            sys.stdin.read()
            os._exit(1)"""
        other = subprocess.Popen([sys.executable, "-c", crash], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.addCleanup(other.stdout.close)
        ready, _, folder = other.stdout.readline().strip().partition(" ")
        self.assertEqual(ready, "ready")
        self.assertEqual(recovery.left_behind(), [])    # it still runs
        other.stdin.close()                             # crashes it
        other.wait()
        media.shutil.rmtree(folder)                     # which it can't do itself any more

        def answer(button):
            def click(box):
                next(b for b in box.buttons() if b.text() == button).click()
            return mock.patch("movimax.window.QMessageBox.exec", click)
        w = self.w
        with answer("Ask me later"):
            w.offer_recovery()
        self.assertEqual(w.state.clips, ())
        with answer("Carry on"):
            w.offer_recovery()
        self.assertEqual(self.spans(), [(0, 2), (5, 10)])
        self.assertEqual(w.windowTitle(), "my film.movimax* - MoviMax")
        self.assertTrue(w.safety.exists)
        # Saving makes the copy unnecessary, the next edit makes a new one
        self.assertTrue(w._save_to(os.path.join(media.FOLDER, "saved.movimax")))
        folder = os.path.join(os.environ["MOVIMAX_DATA"], "unsaved")
        self.assertEqual(os.listdir(folder), [])
        w.edit(w.state.remove_clip(0))
        wait(lambda: w.safety.exists)
        w.saved_state = w.state
        w.close()
        self.assertEqual(os.listdir(folder), [])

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
