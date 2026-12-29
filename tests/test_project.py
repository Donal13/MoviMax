import json
import os
import tempfile
import unittest
from fractions import Fraction

from movimax.project import (AudioTrack, Clip, History, ProjectError, Song, Source, State,
                             load_project, save_project)

A = Source("/v/a.mp4", 100.0, 1920, 1080, audio=(AudioTrack(), AudioTrack()))
B = Source("/v/b.mkv", 50.0, 1280, 720, Fraction(24000, 1001))


def spans(state):
    return [(c.source.name[0], round(c.start, 3), round(c.end, 3)) for c in state.clips]


class Edits(unittest.TestCase):
    def setUp(self):
        self.s = State((Clip(A, 0, 100), Clip(B, 10, 30)))

    def test_locate(self):
        self.assertEqual(self.s.locate(5), (0, 5))
        self.assertEqual(self.s.locate(100), (1, 10))   # a boundary belongs to the next clip
        self.assertEqual(self.s.locate(999), (1, 30))
        self.assertIsNone(State().locate(0))

    def test_split_and_merge(self):
        s = self.s.split(40)
        self.assertEqual(spans(s), [("a", 0, 40), ("a", 40, 100), ("b", 10, 30)])
        self.assertEqual(s.duration, self.s.duration)
        self.assertEqual(len(s.merged()), 2)
        self.assertIs(s.split(40), s)                   # already split there

    def test_remove_range(self):
        self.assertEqual(spans(self.s.remove_range(20, 30)),
                         [("a", 0, 20), ("a", 30, 100), ("b", 10, 30)])
        self.assertEqual(spans(self.s.remove_range(90, 105)), [("a", 0, 90), ("b", 15, 30)])
        self.assertEqual(spans(self.s.remove_range(0, 100)), [("b", 10, 30)])
        self.assertEqual(spans(self.s.remove_range(0, 120)), [])

    def test_keep_range(self):
        self.assertEqual(spans(self.s.keep_range(20, 30)), [("a", 20, 30)])
        self.assertEqual(spans(self.s.keep_range(95, 105)), [("a", 95, 100), ("b", 10, 15)])

    def test_remove_several_ranges(self):
        s = self.s.remove_ranges([(0, 5), (20, 30), (95, 105), (119, 120)])
        self.assertEqual(spans(s), [("a", 5, 20), ("a", 30, 95), ("b", 15, 29)])
        self.assertEqual(self.s.remove_ranges([]), self.s)

    def test_insert(self):
        new = Clip(B, 0, 5)
        self.assertEqual(spans(self.s.insert([new], 40)),
                         [("a", 0, 40), ("b", 0, 5), ("a", 40, 100), ("b", 10, 30)])
        self.assertEqual(spans(self.s.insert([new], 100)),
                         [("a", 0, 100), ("b", 0, 5), ("b", 10, 30)])
        for t, index in ((0, 0), (0.01, 0), (99.99, 1), (120, 2), (999, 2)):
            self.assertIs(self.s.insert([new], t).clips[index], new)
        self.assertEqual(State().insert([new], 3).clips, (new,))

    def test_volume(self):
        s = self.s.split(40).set_sound(0, 0.5, False)
        self.assertEqual([c.gain for c in s.clips], [0.5, 1, 1])
        self.assertEqual(len(s.merged()), 3)            # the same film, but not as loud
        self.assertEqual([c.gain for c in s.split(20).clips], [0.5, 0.5, 1, 1])
        s = s.set_sound(0, 0.5, True, whole_file=True)
        self.assertEqual([c.gain for c in s.clips], [0, 0, 1])
        self.assertEqual(s.clips[0].volume, 0.5)        # remembered while muted
        self.assertEqual(len(s.merged()), 2)

    def test_move(self):
        s = self.s.split(40)
        self.assertEqual(spans(s.move_clip(0, 3)), [("a", 40, 100), ("b", 10, 30), ("a", 0, 40)])
        self.assertEqual(spans(s.move_clip(2, 0)), [("b", 10, 30), ("a", 0, 40), ("a", 40, 100)])
        self.assertEqual(s.move_clip(1, 1), s)
        self.assertEqual(s.move_clip(1, 2), s)

    def test_trim_stays_inside_the_file(self):
        self.assertEqual(self.s.trim_clip(0, start=-5).clips[0].start, 0)
        self.assertEqual(self.s.trim_clip(0, end=500).clips[0].end, 100)
        self.assertGreater(self.s.trim_clip(0, start=500).clips[0].duration, 0)

    def test_snap_is_a_frame_boundary(self):
        t = self.s.snap(103.3) - 100 + 10
        self.assertAlmostEqual(t * B.fps, round(t * B.fps), places=6)
        self.assertAlmostEqual(self.s.snap(7.013), 7.0)

    def test_undo(self):
        h = History(self.s)
        self.assertFalse(h.push(self.s))
        h.push(self.s.remove_clip(0))
        h.undo()
        self.assertEqual(h.state, self.s)
        h.redo()
        self.assertEqual(len(h.state.clips), 1)


class Music(unittest.TestCase):
    def test_songs_follow_each_other_and_loop(self):
        s = State((Clip(A, 0, 100),), (Song("x.mp3", 10), Song("y.mp3", 20)))
        self.assertEqual(s.song_at(5), (0, 5))
        self.assertEqual(s.song_at(15), (1, 5))
        self.assertEqual(s.song_at(35), (0, 5))
        once = State(s.clips, s.songs, music_loop=False)
        self.assertIsNone(once.song_at(35))

    def test_fades(self):
        s = State((Clip(A, 0, 100),), (Song("x.mp3", 10),), music_volume=0.5)
        self.assertEqual([s.music_gain(t) for t in (0, 1, 50, 99, 100)], [0, .25, .5, .25, 0])


class Files(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.video = os.path.join(self.folder, "é clip.mp4")
        open(self.video, "w").close()
        self.project = os.path.join(self.folder, "p.movimax")

    def probe(self, path):
        return Source(path, 60, 640, 480, audio=(AudioTrack(), AudioTrack()))

    def test_round_trip(self):
        source = self.probe(self.video)
        s = State((Clip(source, 1.5, 9, 1, 0.3, True), Clip(source, 20, 30)),
                  (Song(self.video, 60),), 0.5, 0.25, False, False)
        save_project(s, self.project)
        self.assertEqual(load_project(self.project, self.probe), s)

    def test_projects_without_clip_volumes(self):
        """As version 0.1 made them."""
        s = State((Clip(self.probe(self.video), 1.5, 9),))
        save_project(s, self.project)
        with open(self.project, encoding="utf-8") as f:
            data = json.load(f)
        for clip in data["clips"]:
            del clip["volume"], clip["muted"]
        with open(self.project, "w", encoding="utf-8") as f:
            json.dump(data, f)
        self.assertEqual(load_project(self.project, self.probe), s)


    def test_project_folder_can_move(self):
        save_project(State((Clip(self.probe(self.video), 1, 9),)), self.project)
        moved = self.folder + "-moved"
        os.mkdir(moved)
        self.addCleanup(lambda: [os.remove(os.path.join(moved, f)) for f in os.listdir(moved)]
                        and os.rmdir(moved))
        for f in (self.video, self.project):
            os.rename(f, os.path.join(moved, os.path.basename(f)))
        s = load_project(os.path.join(moved, "p.movimax"), self.probe)
        self.assertEqual(os.path.dirname(s.clips[0].source.path), moved)

    def test_missing_file_is_asked_for_once(self):
        gone = Source(os.path.join(self.folder, "gone.mp4"), 60, 640, 480)
        save_project(State((Clip(gone, 1, 9), Clip(gone, 20, 30))), self.project)
        asked = []
        s = load_project(self.project, self.probe, lambda p: asked.append(p))
        self.assertEqual((len(asked), s.clips), (1, ()))
        s = load_project(self.project, self.probe, lambda p: self.video)
        self.assertEqual(len(s.clips), 2)

    def test_rubbish(self):
        for text in ("", "[]", "{}", json.dumps({"movimax": 1, "clips": 3})):
            with open(self.project, "w") as f:
                f.write(text)
            with self.assertRaises(ProjectError):
                load_project(self.project, self.probe)


if __name__ == "__main__":
    unittest.main()
