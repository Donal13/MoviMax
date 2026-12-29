"""Everything that talks to FFmpeg, except the export pipeline."""

import array
import functools
import os
import re
import shutil
import subprocess
import sys
from fractions import Fraction

from .project import AudioTrack, Source

NO_WINDOW = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}


class MediaError(Exception):
    pass


@functools.lru_cache(maxsize=1)
def ffmpeg_path():
    override = os.environ.get("MOVIMAX_FFMPEG")
    if override:
        return override
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        found = shutil.which("ffmpeg")
        if found:
            return found
    raise MediaError("FFmpeg is missing. Run: pip install -r requirements.txt")


def run(*args, timeout=60):
    """Run FFmpeg to completion. Returns (exit code, stdout bytes, stderr text)."""
    try:
        p = subprocess.run([ffmpeg_path(), "-hide_banner", "-nostdin", *map(str, args)],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                           **NO_WINDOW)
    except subprocess.TimeoutExpired as e:
        raise MediaError("FFmpeg took too long to answer.") from e
    except OSError as e:
        raise MediaError(f"FFmpeg couldn't start: {e}") from e
    return p.returncode, p.stdout, p.stderr.decode("utf-8", "replace")


# --- reading files -----------------------------------------------------------

_NTSC = {"23.98": 24000, "29.97": 30000, "47.95": 48000, "59.94": 60000, "119.88": 120000}
_TIME = re.compile(r"(\d+):(\d\d):(\d\d(?:\.\d+)?)")
_STREAM = re.compile(r"^\s+Stream #0:\d+(?:\[\w+\])?(?:\((\w+)\))?: (Video|Audio): (.*)$")


def _seconds(text):
    m = _TIME.search(text)
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 0.0


def parse_info(path, text):
    """Build a Source from what `ffmpeg -i` prints."""
    info = {"path": path, "duration": 0.0}
    audio, current = [], None
    for line in text.splitlines():
        stream = _STREAM.match(line)
        if line.startswith("Input #0, "):
            info["container"] = line[10:].split(", from ")[0]
        elif line.startswith("  Duration:"):
            info["duration"] = _seconds(line.split(",")[0])
        elif stream:
            language, kind, rest = stream[1] or "", stream[2], stream[3]
            current = None
            if kind == "Audio":
                layout = re.search(r"\d+ Hz, ([^,]+)", rest)
                audio.append({"codec": rest.split()[0].strip(","), "language": language,
                              "channels": _channels(layout[1] if layout else ""),
                              "default": "(default)" in rest})
                current = audio[-1]
            elif "vcodec" not in info and "(attached pic)" not in rest:
                _parse_video(info, rest)
                current = info
        elif line.startswith(("  Stream #", "Output #", "At least one")):
            current = None
        elif current is not None:
            if current is info and "rotation of" in line:
                angle = round(float(re.search(r"rotation of (-?[\d.]+)", line)[1]))
                info["rotated"] = angle % 360 != 0
                if angle % 180:
                    info["width"], info["height"] = info["height"], info["width"]
            elif current is not info and re.match(r"\s+title\s+:", line):
                current["title"] = line.split(":", 1)[1].strip()
    return Source(audio=tuple(AudioTrack(**a) for a in audio), **info)


def _channels(layout):
    named = {"mono": 1, "stereo": 2, "quad": 4, "hexagonal": 6, "octagonal": 8}
    word = layout.split("(")[0].strip()
    if word in named:
        return named[word]
    m = re.match(r"(\d+)\.(\d+)", word) or re.match(r"(\d+) channels", word)
    return sum(map(int, m.groups())) if m else 2


def _parse_video(info, rest):
    info["vcodec"] = rest.split()[0].strip(",")
    size = re.search(r", (\d{2,})x(\d{2,})", rest)
    if not size:
        del info["vcodec"]
        return
    w, h = int(size[1]), int(size[2])
    sar = re.search(r"SAR (\d+):(\d+)", rest)
    if sar and int(sar[1]) and int(sar[2]):
        w = round(w * int(sar[1]) / int(sar[2]))
    info["width"], info["height"] = w, h
    rate = re.search(r"([\d.]+)(k?) fps", rest) or re.search(r"([\d.]+)(k?) tbr", rest)
    if rate:
        fps = (Fraction(_NTSC[rate[1]], 1001) if rate[1] in _NTSC
               else Fraction(rate[1]) * (1000 if rate[2] else 1))
        if 1 <= fps <= 1000:
            info["fps"] = fps
    # e.g. yuv420p10le(tv, bt2020nc/bt2020/smpte2084, progressive)
    colour = re.search(r", \w+\(([^)]*)\), \d+x", rest)
    colour = colour[1] if colour else ""
    info["hdr"] = "smpte2084" in colour or "arib-std-b67" in colour
    info["interlaced"] = "top first" in colour or "bottom first" in colour
    matrix = re.search(r"\b(bt709|bt470bg|smpte170m|bt2020nc|bt2020c|smpte240m|fcc|gbr)\b", colour)
    info["matrix"] = matrix[1] if matrix else ""


def probe(path):
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise MediaError(f"“{os.path.basename(path)}” doesn't exist.")
    _, _, text = run("-i", path)
    source = parse_info(path, text)
    if not source.has_video and not source.audio:
        raise MediaError(f"“{source.name}” isn't a video or audio file MoviMax can read.")
    if source.duration <= 0:
        # Some recorders never write the length: read through the file to find it
        _, _, text = run("-i", path, "-map", "0", "-c", "copy", "-f", "null", "-", timeout=600)
        times = re.findall(r"time=(\S+)", text)
        source = Source(**{**source.__dict__, "duration": _seconds(times[-1]) if times else 0.0})
        if source.duration <= 0:
            raise MediaError(f"“{source.name}” is empty or damaged.")
    return source


def thumbnail(source, t, height):
    """A small BMP near source time t. Uses the closest earlier keyframe: quick."""
    _, out, _ = run("-noaccurate_seek", "-ss", f"{max(0.0, t):.3f}", "-i", source.path,
                    "-map", "0:v:0", "-frames:v", 1,
                    "-vf", f"scale={round(height * source.width / source.height)}:{height}",
                    "-c:v", "bmp", "-f", "image2pipe", "-", timeout=30)
    return out


def keyframe_before(source, t):
    """Source time of the last keyframe at or before t."""
    # A hair late, so rounding can't push us to the keyframe before this one
    _, _, text = run("-copyts", "-start_at_zero", "-noaccurate_seek", "-ss", f"{t + 0.002:.6f}",
                     "-i", source.path, "-map", "0:v:0", "-frames:v", 1, "-vf", "showinfo",
                     "-f", "null", "-")
    m = re.search(r"pts_time:\s*(-?[\d.]+)", text)
    if not m:
        raise MediaError(f"Couldn't find a cutting point in “{source.name}”.")
    return max(0.0, min(t, float(m[1])))


LEVELS_PER_SECOND = 50


def level(power):
    """Mean square of a stretch of sound as 0 to 255. The curve leaves quiet
    sounds visible and tells them apart from silence."""
    return min(255, round(255 * max(0.0, power) ** (1 / 6)))


def loudness(source, track, started=lambda process: None):
    """Read through an audio track, yielding its levels (bytes) bit by bit."""
    # FFmpeg squares the sound and averages it down to 400 values a second. The
    # last step is done here: its filter would smear sudden changes too far.
    fine = 8
    graph = (f"[0:a:{track}]aresample=async=1:first_pts=0,aformat=sample_fmts=fltp:"
             "sample_rates=8000:channel_layouts=mono,asplit[a][b];[a][b]amultiply,"
             f"aresample={LEVELS_PER_SECOND * fine}[o]")
    try:
        process = subprocess.Popen(
            [ffmpeg_path(), "-nostdin", "-v", "error", "-i", source.path, "-filter_complex", graph,
             "-map", "[o]", "-f", "f32le", "-"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **NO_WINDOW)
    except OSError as e:
        raise MediaError(f"FFmpeg couldn't start: {e}") from e
    try:
        started(process)
        while data := process.stdout.read(fine * 4 * 1000):
            power = array.array("f", data[:len(data) // 4 * 4])
            yield bytes(level(sum(power[i:i + fine]) / fine) for i in range(0, len(power), fine))
    finally:
        process.kill()
        process.stdout.close()
        process.wait()


# --- capabilities ------------------------------------------------------------

GPU_ENCODERS = (("h264_nvenc", "NVIDIA"), ("h264_qsv", "Intel"), ("h264_amf", "AMD"))


@functools.lru_cache(maxsize=1)
def gpu_encoder():
    """(encoder, maker) for a graphics-card encoder that really works, or None."""
    _, listed, _ = run("-encoders")
    for name, maker in GPU_ENCODERS:
        if name.encode() in listed:
            try:
                code, _, _ = run("-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=25",
                                 "-frames:v", 5, "-pix_fmt", "yuv420p", "-c:v", name,
                                 "-f", "null", "-", timeout=20)
            except MediaError:
                continue
            if code == 0:
                return name, maker
    return None


@functools.lru_cache(maxsize=1)
def can_tonemap():
    _, listed, _ = run("-filters")
    return b" zscale " in listed and b" tonemap " in listed
