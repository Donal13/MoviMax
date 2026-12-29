"""Small generated videos whose every frame and moment can be identified."""

import array
import atexit
import glob
import os
import shutil
import sys
import tempfile
import time

from movimax import ffmpeg

W, H = 160, 96
PREFIX = "movimax-test-"
FOLDER = tempfile.mkdtemp(prefix=PREFIX)


let_go = []     # called while waiting for files to be free


@atexit.register
def _clean_up():
    for _ in range(100):
        for release in let_go:
            release()
        shutil.rmtree(FOLDER, ignore_errors=True)
        if not os.path.exists(FOLDER):
            return
        time.sleep(0.05)
    print(f"The tests left {FOLDER} behind", file=sys.stderr, flush=True)
    os._exit(1)


# Runs that were stopped halfway couldn't clean up
for _old in glob.glob(os.path.join(glob.escape(tempfile.gettempdir()), PREFIX + "*")):
    if time.time() - os.path.getmtime(_old) > 24 * 3600:
        shutil.rmtree(_old, ignore_errors=True)



def make(name, *args):
    path = os.path.join(FOLDER, name)
    if not os.path.exists(path):
        code, _, err = ffmpeg.run("-y", "-v", "error", *args, path)
        assert code == 0, err
    return path


def movie(name="movie.mp4", *extra):
    """10 s at 25 fps. Frame n has brightness 30 + (n mod 100) * 2, and there is
    a tone during odd seconds only."""
    return make(name, "-f", "lavfi", "-i",
                f"nullsrc=s={W}x{H}:r=25:d=10,geq=lum='30+mod(N,100)*2':cb=128:cr=128",
                "-f", "lavfi", "-i", "aevalsrc='0.5*sin(2*PI*440*t)*mod(floor(t),2)':s=48000:d=10",
                "-c:v", "libx264", "-crf", "8", "-g", "50", "-pix_fmt", "yuv420p", *extra)


def silent_portrait():
    return make("silent portrait.webm", "-f", "lavfi", "-i", "testsrc2=s=96x160:r=30000/1001:d=3",
                "-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8")


def tone(name="song.mp3", seconds=3):
    return make(name, "-f", "lavfi", "-i", f"sine=f=1000:d={seconds}")


def frames(path):
    """The frame number (mod 100) shown by each frame of a video made from movie()."""
    _, out, _ = ffmpeg.run("-v", "error", "-i", path, "-map", "0:v", "-fps_mode", "passthrough",
                           "-vf", "crop=2:2,format=gray", "-f", "rawvideo", "-")
    # "gray" is full range, the video is not
    return [round((out[i] * 219 / 255 + 16 - 30) / 2) for i in range(0, len(out), 4)]


def loudness(path, step=0.1):
    """Peak level of each `step` seconds of the sound, 0..1."""
    _, out, _ = ffmpeg.run("-v", "error", "-i", path, "-map", "0:a", "-ac", 1, "-ar", 8000,
                           "-f", "s16le", "-")
    pcm = array.array("h", out)
    n = int(8000 * step)
    return [max(map(abs, pcm[i:i + n])) / 32768 for i in range(0, len(pcm) - n // 2, n)]
