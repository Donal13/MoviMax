import unittest

from movimax import ffmpeg
from movimax.project import AudioTrack, Clip, Source, State
from movimax.sound import RATE, level, quiet_parts
from tests import media

FILE = Source("/v/a.mp4", 60.0, 1920, 1080, audio=(AudioTrack(),))


def spans(parts):
    return [(round(p.start, 2), round(p.end, 2)) for p in parts]


class Reading(unittest.TestCase):
    def test_levels_follow_the_sound(self):
        """The test film has a tone during odd seconds only."""
        levels = b"".join(ffmpeg.loudness(ffmpeg.probe(media.movie()), 0))
        self.assertAlmostEqual(len(levels) / RATE, 10, delta=0.1)
        for i, v in enumerate(levels[:10 * RATE]):
            if 2 <= i % RATE < RATE - 2:            # skip the very edges
                self.assertEqual(v > level(-15), i // RATE % 2 == 1, (i, v))
        self.assertAlmostEqual(levels[75], level(-9), delta=3)      # a sine of 0.5

    def test_quiet_parts_of_a_real_film(self):
        movie = ffmpeg.probe(media.movie())
        levels = b"".join(ffmpeg.loudness(movie, 0))
        parts = quiet_parts(State((Clip(movie, 0, 10),)), lambda c: (levels, True), level(-38), 0.5)
        self.assertEqual(len(parts), 5)
        for n, p in enumerate(parts):
            self.assertAlmostEqual(p.start, n * 2 + (0.2 if n else 0), delta=0.05)
            self.assertAlmostEqual(p.end, n * 2 + 0.8, delta=0.05)

    def test_stops_when_told_to(self):
        running = []
        reading = ffmpeg.loudness(ffmpeg.probe(media.movie()), 0, running.append)
        next(reading)
        reading.close()
        self.assertIsNotNone(running[0].poll())


class Finding(unittest.TestCase):
    def find(self, state, loud=(), complete=True, shortest=1.0, length=60):
        """Quiet parts of a file that is loud during the given spans."""
        levels = bytearray(length * RATE)
        for a, b in loud:
            levels[round(a * RATE):round(b * RATE)] = bytes([200]) * round((b - a) * RATE)
        return quiet_parts(state, lambda c: (levels, complete), level(-38), shortest)

    def test_leaves_a_margin_beside_the_sound_only(self):
        s = State((Clip(FILE, 0, 60),))
        self.assertEqual(spans(self.find(s, [(10, 20), (30, 40)])),
                         [(0, 9.8), (20.2, 29.8), (40.2, 60)])

    def test_short_pauses_are_left_alone(self):
        s = State((Clip(FILE, 0, 60),))
        loud = [(0, 20), (20.9, 40), (42, 60)]
        self.assertEqual(spans(self.find(s, loud)), [(40.2, 41.8)])
        self.assertEqual(spans(self.find(s, loud, shortest=0.5)), [(20.2, 20.72), (40.2, 41.8)])

    def test_follows_the_cuts(self):
        s = State((Clip(FILE, 25, 35), Clip(FILE, 5, 15)))
        parts = self.find(s, [(10, 20), (30, 40)])
        self.assertEqual(spans(parts), [(0, 4.8), (10, 14.8)])
        self.assertTrue(parts[1].has(FILE.path, 7))
        self.assertFalse(parts[1].has(FILE.path, 12))
        self.assertEqual(spans(self.find(s.remove_ranges([(p.start, p.end) for p in parts]),
                                         [(10, 20), (30, 40)])), [])

    def test_sound_that_ends_early_or_is_still_being_read(self):
        s = State((Clip(FILE, 0, 60),))
        self.assertEqual(spans(self.find(s, [(0, 20)], length=20)), [(20.2, 60)])
        self.assertEqual(spans(self.find(s, [(0, 20)], length=30, complete=False)), [(20.2, 29.8)])

    def test_a_clip_without_sound_is_not_quiet(self):
        silent = Source("/v/b.mp4", 60.0, 1920, 1080)
        self.assertEqual(self.find(State((Clip(silent, 0, 60),))), [])


if __name__ == "__main__":
    unittest.main()
