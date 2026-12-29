import os
import threading
import unittest

from movimax import ffmpeg
from movimax.export import Cancelled, Exporter, Settings, cannot_copy_reason, output_format
from movimax.project import Clip, Song, State
from tests import media

CPU = Settings(gpu=False)


class Export(unittest.TestCase):
    def setUp(self):
        self.movie = ffmpeg.probe(media.movie())
        self.out = os.path.join(media.FOLDER, self.id().rsplit(".", 1)[1] + ".mp4")

    def export(self, state, settings=CPU, **kw):
        seen = []
        Exporter(state, self.out, settings, seen.append, **kw).run()
        self.assertEqual(seen, sorted(seen))
        self.assertEqual(seen[-1], 1.0)
        self.assertEqual([f for f in os.listdir(media.FOLDER) if f.startswith(".movimax")], [])
        return ffmpeg.probe(self.out)

    def assertFrames(self, expected):
        got = media.frames(self.out)
        self.assertEqual(len(got), len(expected))
        # Compression can nudge the odd frame's brightness; a real slip moves them all
        wrong = [(i, g, e) for i, (g, e) in enumerate(zip(got, expected)) if g != e]
        self.assertTrue(all(abs(g - e) == 1 for _, g, e in wrong), wrong)
        self.assertLessEqual(len(wrong), len(got) // 10, wrong)

    def assertSound(self, heard):
        """heard: for each second, whether the tone should be there."""
        level = media.loudness(self.out)
        self.assertAlmostEqual(len(level) / 10, len(heard), delta=0.1)
        for i, on in enumerate(heard):
            for v in level[i * 10 + 1:i * 10 + 9]:      # skip the very edges
                self.assertEqual(v > 0.2, on, (i, level))

    def test_cut_is_frame_exact_and_in_sync(self):
        s = State((Clip(self.movie, 0, 10),)).remove_range(2, 5)
        self.export(s)
        self.assertFrames([n % 100 for n in [*range(50), *range(125, 250)]])
        self.assertSound([False, True, True, False, True, False, True])

    def test_many_cuts_do_not_drift(self):
        s = State(tuple(Clip(self.movie, i + 0.04, i + 1.0) for i in range(10)) * 3)
        self.export(s)
        self.assertFrames([n % 100 for _ in range(3) for i in range(10)
                           for n in range(i * 25 + 1, i * 25 + 25)])
        level = media.loudness(self.out, 0.96)
        self.assertEqual([v > 0.2 for v in level[1:30:2]], [True] * 15)

    def test_fast_starts_at_the_keyframe(self):
        s = State((Clip(self.movie, 2, 3), Clip(self.movie, 5, 6)))
        info = self.export(s, Settings(fast=True))
        self.assertAlmostEqual(info.duration, 3, delta=0.4)     # may run a few frames over
        got = media.frames(self.out)
        self.assertEqual(got[:24], list(range(50, 74)))
        first = got.index(0)                # 4 s, the keyframe before 5 s
        self.assertLess(first, 32)
        self.assertEqual(got[first:first + 48], list(range(48)))

    def test_mixed_sources(self):
        """Different sizes, rates and codecs, and a clip with no sound."""
        other = ffmpeg.probe(media.silent_portrait())
        info = self.export(State((Clip(other, 0, 2), Clip(self.movie, 5, 9))))
        self.assertEqual((info.width, info.height, info.fps), (media.W, media.H, 25))
        self.assertEqual(len(media.frames(self.out)), 150)
        self.assertSound([False, False, True, False, True, False])

    def test_soundtrack_loops_under_the_film(self):
        s = State((Clip(self.movie, 0, 8),), (Song(media.tone(), 3),), clip_volume=0,
                  music_volume=1.0)
        self.export(s)
        level = media.loudness(self.out)
        self.assertLess(level[0], level[10])
        self.assertLess(level[-1], level[-10])
        self.assertGreater(min(level[22:58]), 0.08)     # no hole where it loops

    def test_volume_of_each_clip(self):
        full = 0.5 * 0.707      # a tone of 0.5, less 3 dB for going from mono to stereo
        loud, soft, muted = (Clip(self.movie, 1, 2), Clip(self.movie, 1, 2, volume=0.25),
                             Clip(self.movie, 1, 2, muted=True))
        for settings in (CPU, Settings(fast=True)):
            whole = [Clip(self.movie, 0, 10, volume=0.25)] if settings.fast else [loud, soft, muted]
            self.export(State(tuple(whole)), settings)
            level = media.loudness(self.out)
            if settings.fast:
                self.assertAlmostEqual(level[15], full / 4, delta=0.02)
            else:
                for at, expected in ((5, full), (15, full / 4), (25, 0)):
                    self.assertAlmostEqual(level[at], expected, delta=0.03)

    def test_soundtrack_once(self):

        s = State((Clip(self.movie, 0, 6),), (Song(media.tone(), 3),), clip_volume=0,
                  music_loop=False, music_volume=1.0)
        self.export(s)
        level = media.loudness(self.out)
        self.assertGreater(level[15], 0.08)
        self.assertLess(max(level[32:]), 0.01)

    def test_smaller_size_and_surround(self):
        info = self.export(State((Clip(self.movie, 0, 1),)),
                           Settings(height=48, quality="Small file", gpu=False, surround=True))
        self.assertEqual((info.width, info.height, info.audio[0].channels), (80, 48, 6))

    def test_gpu_if_there_is_one(self):
        if not ffmpeg.gpu_encoder():
            self.skipTest("no graphics-card encoder here")
        big = ffmpeg.probe(media.make("big.mp4", "-i", media.movie(), "-vf",
                                      "scale=640:384:flags=neighbor", "-crf", "8"))
        self.export(State((Clip(big, 1, 2), Clip(big, 5, 6))), Settings(gpu=True))
        self.assertFrames([*range(25, 50), *range(25, 50)])

    def test_cancel_leaves_nothing_behind(self):
        job = Exporter(State((Clip(self.movie, 0, 10),) * 5), self.out, CPU)
        threading.Timer(0.3, job.cancel).start()
        with self.assertRaises(Cancelled):
            job.run()
        self.assertFalse(os.path.exists(self.out))
        self.assertEqual([f for f in os.listdir(media.FOLDER) if f.startswith(".movimax")], [])

    def test_never_overwrites_a_source(self):
        with self.assertRaises(ffmpeg.MediaError):
            Exporter(State((Clip(self.movie, 0, 1),)), self.movie.path, CPU).run()
        self.assertGreater(ffmpeg.probe(self.movie.path).duration, 9)


class Choices(unittest.TestCase):
    def test_when_fast_is_offered(self):
        movie = ffmpeg.probe(media.movie())
        other = ffmpeg.probe(media.silent_portrait())
        self.assertEqual(cannot_copy_reason(State((Clip(movie, 0, 1), Clip(movie, 3, 4)))), "")
        self.assertTrue(cannot_copy_reason(State((Clip(other, 0, 1),))))
        self.assertTrue(cannot_copy_reason(State((Clip(movie, 0, 1), Clip(other, 0, 1)))))

    def test_size_follows_the_largest_clip(self):
        movie = ffmpeg.probe(media.movie())
        self.assertEqual(output_format(State((Clip(movie, 0, 1),))), (media.W, media.H, 25))


if __name__ == "__main__":
    unittest.main()
