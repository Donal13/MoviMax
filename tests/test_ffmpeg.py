import os
import unittest
from fractions import Fraction

from movimax import ffmpeg
from tests import media

BLURAY = """\
Input #0, matroska,webm, from 'x.mkv':
  Metadata:
    title           : A film
  Duration: 01:52:03.50, start: 0.000000, bitrate: 60000 kb/s
  Stream #0:0(eng): Video: hevc (Main 10), yuv420p10le(tv, bt2020nc/bt2020/smpte2084), 3840x2160 [SAR 1:1 DAR 16:9], 23.98 fps, 23.98 tbr, 1k tbn (default)
  Stream #0:1(eng): Audio: truehd (Dolby TrueHD + Dolby Atmos), 48000 Hz, 7.1, s32 (24 bit) (default)
    Metadata:
      title           : Main
  Stream #0:2(fre): Audio: ac3, 48000 Hz, 5.1(side), fltp, 640 kb/s
    Metadata:
      title           : Commentaire
  Stream #0:3(eng): Subtitle: hdmv_pgs_subtitle
    Metadata:
      title           : Not a sound track
  Stream #0:4: Video: mjpeg (Baseline), yuvj420p(pc, bt470bg/unknown/unknown), 600x900 [SAR 1:1 DAR 2:3], 90k tbr, 90k tbn (attached pic)
"""

PHONE = """\
Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'IMG, from 1.mov':
  Duration: 00:00:07.25, start: 0.000000, bitrate: 9000 kb/s
  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p(tv, bt709, top first), 1920x1080, 9000 kb/s, 29.97 fps, 29.97 tbr, 600 tbn (default)
    Side data:
      displaymatrix: rotation of -90.00 degrees
  Stream #0:1[0x2](und): Audio: aac (LC) (mp4a / 0x6134706D), 44100 Hz, mono, fltp, 96 kb/s (default)
"""

DVD = """\
Input #0, mpeg, from 'x.vob':
  Duration: 00:20:00.00, start: 0.280000, bitrate: 6000 kb/s
  Stream #0:0[0x1e0]: Video: mpeg2video (Main), yuv420p(tv, smpte170m, bottom first), 720x480 [SAR 32:27 DAR 16:9], 29.97 fps, 29.97 tbr, 90k tbn
"""


class ReadingInfo(unittest.TestCase):
    def test_film(self):
        s = ffmpeg.parse_info("x.mkv", BLURAY)
        self.assertEqual((s.width, s.height, s.fps), (3840, 2160, Fraction(24000, 1001)))
        self.assertAlmostEqual(s.duration, 6723.5)
        self.assertTrue(s.hdr)
        self.assertEqual([(a.language, a.channels, a.title) for a in s.audio],
                         [("eng", 8, "Main"), ("fre", 6, "Commentaire")])

    def test_phone(self):
        s = ffmpeg.parse_info("x.mov", PHONE)
        self.assertEqual((s.width, s.height), (1080, 1920))
        self.assertTrue(s.rotated and s.interlaced)
        self.assertEqual((s.matrix, s.audio[0].channels), ("bt709", 1))
        self.assertIn("mp4", s.container)

    def test_dvd_is_widescreen(self):
        s = ffmpeg.parse_info("x.vob", DVD)
        self.assertEqual((s.width, s.height, s.audio), (853, 480, ()))


class RealFiles(unittest.TestCase):
    def test_probe(self):
        s = ffmpeg.probe(media.movie())
        self.assertEqual((s.width, s.height, s.fps, s.vcodec), (media.W, media.H, 25, "h264"))
        self.assertAlmostEqual(s.duration, 10, delta=0.05)
        self.assertEqual(len(s.audio), 1)

    def test_song_and_rubbish(self):
        self.assertFalse(ffmpeg.probe(media.tone()).has_video)
        bad = os.path.join(media.FOLDER, "bad.mp4")
        with open(bad, "w") as f:
            f.write("not a video")
        for path in (bad, os.path.join(media.FOLDER, "missing.mp4")):
            with self.assertRaises(ffmpeg.MediaError):
                ffmpeg.probe(path)

    def test_keyframe_before(self):
        s = ffmpeg.probe(media.movie())     # keyframes every 2 s
        for t, key in ((0, 0), (1.96, 0), (2.0, 2), (3.4, 2), (9.9, 8)):
            self.assertAlmostEqual(ffmpeg.keyframe_before(s, t), key, places=3)

    def test_thumbnail(self):
        self.assertEqual(ffmpeg.thumbnail(ffmpeg.probe(media.movie()), 5, 48)[:2], b"BM")


if __name__ == "__main__":
    unittest.main()
