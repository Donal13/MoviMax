"""Turns a State into an MP4.

Each clip is rendered to its own pair of temporary files, one for picture and
one for sound (uncompressed, cut to exactly the picture's length). They are
then joined in one last pass that copies the picture, mixes in the music and
compresses the sound once. That way clips of any size or format can be mixed,
there are no clicks at the joins, sound can't drift out of sync however many
cuts there are, and memory use stays flat.
"""

import os
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass, replace
from fractions import Fraction

from . import ffmpeg
from .ffmpeg import MediaError
from .project import MUSIC_FADE

RATE = 48000
QUALITIES = {"High": (18, 19), "Balanced": (21, 24), "Small file": (25, 30)}  # x264 crf, GPU cq
COPY_CODECS = ("h264", "hevc")
COPY_CONTAINERS = ("mp4", "matroska")


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class Settings:
    fast: bool = False          # copy the picture as it is, cutting at keyframes
    height: int = 0             # 0: same as the source
    quality: str = "High"
    gpu: bool = True
    surround: bool = False


def cannot_copy_reason(state):
    """Why a fast export isn't possible, or "" if it is."""
    sources = {c.source.path: c.source for c in state.clips}
    if len(sources) != 1:
        return "only when every clip comes from the same file"
    s = next(iter(sources.values()))
    if s.vcodec not in COPY_CODECS or not any(c in s.container for c in COPY_CONTAINERS):
        return "only for H.264 or HEVC video in MP4, MOV or MKV files"
    if s.rotated:
        return "not for video that was filmed rotated"
    return ""


def output_format(state, height=0):
    """(width, height, fps) for a full export."""
    shapes = {}
    for c in state.clips:
        size = c.source.width, c.source.height
        shapes[size] = shapes.get(size, 0) + c.duration
    # The most detailed clip decides; between equals, the one used most
    w, h = max(shapes, key=lambda size: (size[0] * size[1], shapes[size]))
    if height and height < min(w, h):       # "1080p" means the short side
        w, h = w * height / min(w, h), h * height / min(w, h)
    seconds = {}
    for c in state.clips:
        seconds[c.source.fps] = seconds.get(c.source.fps, 0) + c.duration
    fps = min(Fraction(60), max(seconds, key=seconds.get))
    return max(2, round(w / 2) * 2), max(2, round(h / 2) * 2), fps


def video_filter(source, width, height, fps, frames):
    scale = min(width / source.width, height / source.height)
    w = min(width, max(2, round(source.width * scale / 2) * 2))
    h = min(height, max(2, round(source.height * scale / 2) * 2))
    chain = ["bwdif=deint=interlaced"] if source.interlaced else []
    chain.append(f"fps={fps}:start_time=0")
    if source.hdr and ffmpeg.can_tonemap():
        chain += [f"scale={w}:{h}:flags=bicubic", "zscale=t=linear:npl=100", "format=gbrpf32le",
                  "zscale=p=bt709", "tonemap=hable:desat=0", "zscale=t=bt709:m=bt709:r=tv"]
    else:
        guess = "" if source.matrix else (
            ":in_color_matrix=" + ("bt709" if source.height >= 720 else "bt601"))
        # Without accurate rounding the picture comes out a touch darker
        chain.append(f"scale={w}:{h}:flags=bicubic+accurate_rnd+full_chroma_int"
                     f":out_color_matrix=bt709:out_range=tv{guess}")
    chain += ["format=yuv420p", f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2", "setsar=1",
              "setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709",
              # Hold the last frame if the file runs out early, then cut to length
              "tpad=stop=-1:stop_mode=clone", f"trim=end_frame={frames}"]
    return ",".join(chain)


def encoder_args(settings):
    crf, cq = QUALITIES[settings.quality]
    gpu = ffmpeg.gpu_encoder() if settings.gpu else None
    if gpu is None:
        return ["-c:v", "libx264", "-preset", "medium", "-crf", crf, "-profile:v", "high"]
    name = gpu[0]
    return ["-c:v", name, "-profile:v", "high"] + {
        # Without a high ceiling its own bitrate limit wins over the quality asked for
        "h264_nvenc": ["-preset", "p4", "-rc", "vbr", "-cq", cq, "-b:v", 0,
                       "-maxrate", "120M", "-bufsize", "240M"],
        "h264_qsv": ["-preset", "medium", "-global_quality", cq],
        "h264_amf": ["-quality", "quality", "-rc", "cqp", "-qp_i", cq, "-qp_p", cq, "-qp_b", cq],
    }[name]


class Exporter:
    """Runs one export. Call run() on a worker thread; cancel() from anywhere."""

    def __init__(self, state, target, settings, progress=lambda fraction: None, music_offset=0.0):
        self.state = replace(state, clips=tuple(state.merged()))
        self.target = os.path.abspath(target)
        self.settings = settings
        self.progress = progress
        self.music_offset = music_offset
        self.layout = "5.1" if settings.surround else "stereo"
        self._cancel = threading.Event()
        self._proc = None
        self._done = 0.0

    def cancel(self):
        self._cancel.set()
        proc = self._proc
        if proc:
            proc.kill()

    def run(self):
        inputs = {c.source.path for c in self.state.clips} | {s.path for s in self.state.songs}
        for path in inputs:
            if not os.path.isfile(path):
                raise MediaError(f"“{os.path.basename(path)}” has been moved or deleted.")
            if os.path.exists(self.target) and os.path.samefile(path, self.target):
                raise MediaError("That would overwrite a file this project uses. "
                                 "Please choose another name.")
        try:
            # Beside the result: the system's temp drive may be small
            self.work = tempfile.mkdtemp(prefix=".movimax-", dir=os.path.dirname(self.target))
        except OSError as e:
            raise MediaError(f"Can't write to that folder: {e.strerror}") from e
        try:
            render = self._copy_clip if self.settings.fast else self._encode_clip
            if not self.settings.fast:
                self.format = output_format(self.state, self.settings.height)
            total = self.state.duration
            # Copying pictures takes no time, so then the sound is most of the work
            self.join_share = 0.85 if self.settings.fast else 0.1
            lengths = []
            for i, clip in enumerate(self.state.clips):
                lengths.append(render(i, clip, (1 - self.join_share) * clip.duration / total))
            self._join(lengths)
            os.replace(self._path("out.mp4"), self.target)
            self.progress(1.0)
        except OSError as e:
            raise MediaError(f"Couldn't save the video: {e.strerror}") from e
        finally:
            shutil.rmtree(self.work, ignore_errors=True)

    # --- steps ---

    def _encode_clip(self, i, clip, share):
        width, height, fps = self.format
        frames = max(1, round(clip.duration * fps))
        length = Fraction(frames) / fps
        # Start 2 ms early so rounding can't lose the first frame
        args = ["-ss", f"{max(0.0, clip.start - 0.002):.6f}",
                "-t", f"{clip.duration + 1:.6f}", "-i", clip.source.path]
        graph = f"[0:v:0]{video_filter(clip.source, width, height, fps, frames)}[v]"
        timescale = fps.numerator if fps.numerator >= 1000 else fps.numerator * 1000
        self._ffmpeg([*args, *self._audio_args(clip, length, graph),
                      "-map", "[v]", *encoder_args(self.settings),
                      "-video_track_timescale", timescale, self._path(f"{i}.mp4"),
                      "-map", "[a]", "-rf64", "auto", self._path(f"{i}.wav")],
                     share, float(length))
        return length

    def _copy_clip(self, i, clip, share):
        start = ffmpeg.keyframe_before(clip.source, clip.start)
        video = self._path(f"{i}.mp4")
        # Drop frames that lean on the part before the cut, and count from zero
        tidy = "noise=drop='lt(pts,startpts)',setts=pts=PTS-STARTPTS:dts=DTS-STARTPTS"
        tag = ["-tag:v", "hvc1"] if clip.source.vcodec == "hevc" else []
        self._ffmpeg(["-ss", f"{start + 0.002:.6f}", "-t", f"{clip.end - start:.6f}",
                      "-i", clip.source.path, "-map", "0:v:0", "-c", "copy", "-bsf:v", tidy,
                      *tag, video], share * 0.7, clip.end - start)
        length = self._measure(video)
        self._ffmpeg(["-ss", f"{start:.6f}", "-t", f"{float(length) + 1:.6f}",
                      "-i", clip.source.path, *self._audio_args(clip, length),
                      "-map", "[a]", "-rf64", "auto", self._path(f"{i}.wav")],
                     share * 0.3, float(length))
        return length

    def _audio_args(self, clip, length, graph=""):
        """Filter arguments giving [a]: exactly `length` seconds of sound."""
        extra = []
        if clip.source.audio:
            chain = f"[0:a:{clip.audio}]aresample={RATE}:async=1:first_pts=0,"
        else:
            extra = ["-f", "lavfi", "-i", f"anullsrc=r={RATE}:cl=stereo"]
            chain = "[1:a]"
        if clip.gain != 1:
            chain += f"volume={clip.gain:.3f},"
        chain += (f"aformat=sample_fmts=s16:channel_layouts={self.layout},apad,"

                  f"atrim=end_sample={round(length * RATE)}[a]")
        return [*extra, "-filter_complex", f"{graph};{chain}" if graph else chain]

    def _measure(self, video):
        """Exact length of a copied piece, from its packet times."""
        code, out, err = ffmpeg.run("-v", "error", "-i", video, "-map", "0:v", "-c", "copy",
                                    "-f", "framecrc", "-", timeout=1800)
        base, first, last = None, None, None
        for line in out.decode().splitlines():
            if line.startswith("#tb 0:"):
                base = Fraction(line.split(":")[1].strip())
            elif line and not line.startswith("#"):
                pts, duration = (int(x) for x in line.split(",")[2:4])
                first = pts if first is None else min(first, pts)
                last = pts + duration if last is None else max(last, pts + duration)
        if code or base is None or first is None:
            raise MediaError("The fast method doesn't work for this file. "
                             "Please use exact cuts instead.\n" + err[-500:])
        return (last - first) * base

    def _join(self, lengths):
        for kind in ("mp4", "wav"):
            with open(self._path(f"{kind}.txt"), "w", encoding="utf-8") as f:
                f.write("ffconcat version 1.0\n")
                for i, length in enumerate(lengths):
                    f.write(f"file {i}.{kind}\nduration {float(length):.6f}\n")
        total = float(sum(lengths))
        args = ["-f", "concat", "-i", self._path("mp4.txt"),
                "-f", "concat", "-i", self._path("wav.txt")]
        state = self.state
        graph = f"[1:a]volume={state.clip_volume:.3f}"
        remaining = self.join_share
        if state.songs:
            self._render_music(0.02)
            remaining -= 0.02
            args += [*(["-stream_loop", -1] if state.music_loop else []),
                     "-i", self._path("music.wav")]
            music = [f"atrim=start={self.music_offset:.3f}:end={self.music_offset + total:.3f}",
                     "asetpts=PTS-STARTPTS", f"volume={state.music_volume:.3f}"]
            end = total if state.music_loop else min(
                total, max(0.0, state.music_length - self.music_offset))
            fade = min(MUSIC_FADE, end / 4)
            if state.music_fade and fade > 0:
                music += [f"afade=t=in:d={fade:.3f}", f"afade=t=out:st={end - fade:.3f}:d={fade:.3f}"]
            graph += (f"[c];[2:a]{','.join(music)}[m];[c][m]amix=inputs=2:duration=first:"
                      "normalize=0,alimiter=limit=0.97:level=disabled:latency=1")
        self._ffmpeg([*args, "-filter_complex", graph + "[a]", "-map", "0:v", "-map", "[a]",
                      "-c:v", "copy",
                      # "fast" is also the better method at bitrates this high
                      "-c:a", "aac", "-aac_coder", "fast",
                      "-b:a", "448k" if self.settings.surround else "256k",
                      "-map_metadata", -1, "-movflags", "+faststart", self._path("out.mp4")],
                     remaining, total)

    def _render_music(self, share):
        """All the songs back to back, as one file that can be looped."""
        args, graph = [], ""
        for i, song in enumerate(self.state.songs):
            args += ["-i", song.path]
            graph += (f"[{i}:a:0]aresample={RATE},aformat=sample_fmts=s16:"
                      f"channel_layouts={self.layout}[s{i}];")
        n = len(self.state.songs)
        graph += "".join(f"[s{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1[a]"
        self._ffmpeg([*args, "-filter_complex", graph, "-map", "[a]", "-rf64", "auto",
                      self._path("music.wav")], share, self.state.music_length)

    # --- running FFmpeg ---

    def _path(self, name):
        return os.path.join(self.work, name)

    def _ffmpeg(self, args, share, seconds):
        """Run one step, which is `share` of the job and yields `seconds`."""
        if self._cancel.is_set():
            raise Cancelled
        log = self._path("log.txt")
        with open(log, "wb") as errors:
            self._proc = subprocess.Popen(
                [ffmpeg.ffmpeg_path(), "-hide_banner", "-nostdin", "-y", "-v", "error",
                 "-nostats", "-progress", "pipe:1", *map(str, args)],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors,
                **ffmpeg.NO_WINDOW)
            if self._cancel.is_set():       # cancelled while it was starting
                self._proc.kill()
            for line in self._proc.stdout:
                key, _, value = line.strip().partition(b"=")
                if key == b"out_time_us" and value.lstrip(b"-").isdigit():
                    done = max(0.0, min(1.0, int(value) / 1e6 / max(seconds, 0.001)))
                    self.progress(min(0.999, self._done + share * done))
            code = self._proc.wait()
            self._proc.stdout.close()
            self._proc = None
        if self._cancel.is_set():
            raise Cancelled
        if code:
            with open(log, encoding="utf-8", errors="replace") as f:
                raise MediaError("The video couldn't be made. FFmpeg said:\n" + f.read()[-1500:])
        self._done += share
