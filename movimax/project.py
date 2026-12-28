"""The edit itself: clips in order, plus an optional soundtrack.

Everything here is immutable and free of Qt. Each edit returns a new State,
which makes undo a list of earlier States. Times are in seconds. "Timeline"
time runs across the joined clips; "source" time is inside one file.
"""

import json
import os
from dataclasses import asdict, dataclass, field, replace
from fractions import Fraction
from pathlib import Path

EPS = 1e-4          # closer than this is the same moment
MIN_CLIP = 0.04     # shorter leftovers than this are dropped
MUSIC_FADE = 2.0


@dataclass(frozen=True)
class AudioTrack:
    codec: str = ""
    channels: int = 2
    language: str = ""
    title: str = ""
    default: bool = False


@dataclass(frozen=True)
class Source:
    """What we know about a media file. Width and height are as displayed."""
    path: str
    duration: float
    width: int = 0
    height: int = 0
    fps: Fraction = Fraction(25)
    vcodec: str = ""
    container: str = ""
    matrix: str = ""        # colour matrix, "" if the file doesn't say
    hdr: bool = False
    interlaced: bool = False
    rotated: bool = False
    audio: tuple = ()

    @property
    def has_video(self):
        return self.width > 0

    @property
    def name(self):
        return os.path.basename(self.path)

    def snap(self, t):
        """The nearest frame boundary to source time t."""
        return min(self.duration, max(0.0, float(round(t * self.fps) / self.fps)))


@dataclass(frozen=True)
class Clip:
    source: Source
    start: float
    end: float
    audio: int = 0          # which of the source's audio tracks

    @property
    def duration(self):
        return self.end - self.start

    def continues_into(self, other):
        return (self.source.path == other.source.path and self.audio == other.audio
                and abs(self.end - other.start) < EPS)


@dataclass(frozen=True)
class Song:
    path: str
    duration: float

    @property
    def name(self):
        return os.path.basename(self.path)


@dataclass(frozen=True)
class State:
    clips: tuple = ()
    songs: tuple = ()
    clip_volume: float = 1.0
    music_volume: float = 0.6
    music_loop: bool = True
    music_fade: bool = True

    @property
    def duration(self):
        return sum(c.duration for c in self.clips)

    def starts(self):
        """Timeline time at which each clip begins."""
        out, t = [], 0.0
        for c in self.clips:
            out.append(t)
            t += c.duration
        return out

    def locate(self, t):
        """(clip index, source time) at timeline time t, or None if empty."""
        if not self.clips:
            return None
        t = max(0.0, t)
        for i, (c, s) in enumerate(zip(self.clips, self.starts())):
            if t < s + c.duration - EPS:
                return i, c.start + max(0.0, t - s)
        return len(self.clips) - 1, self.clips[-1].end

    def snap(self, t):
        """Move t to the nearest frame boundary."""
        found = self.locate(t)
        if found is None:
            return 0.0
        i, src = found
        c = self.clips[i]
        src = min(c.end, max(c.start, c.source.snap(src)))
        return self.starts()[i] + src - c.start

    # --- edits ---

    def add(self, clips, index=None):
        index = len(self.clips) if index is None else index
        return replace(self, clips=self.clips[:index] + tuple(clips) + self.clips[index:])

    def split(self, t):
        found = self.locate(t)
        if found is None:
            return self
        i, src = found
        c = self.clips[i]
        if src - c.start < MIN_CLIP or c.end - src < MIN_CLIP:
            return self
        parts = (replace(c, end=src), replace(c, start=src))
        return replace(self, clips=self.clips[:i] + parts + self.clips[i + 1:])

    def _pieces(self, a, b):
        """(before a, between a and b, after b), each a list of clips."""
        parts = ([], [], [])
        for c, s in zip(self.clips, self.starts()):
            e = s + c.duration
            for part, lo, hi in ((parts[0], s, min(e, a)), (parts[1], max(s, a), min(e, b)),
                                 (parts[2], max(s, b), e)):
                if lo <= s + EPS and hi >= e - EPS:
                    part.append(c)      # untouched: keep the exact values
                elif hi - lo >= MIN_CLIP - EPS:
                    part.append(replace(c, start=c.start + max(0.0, lo - s),
                                        end=c.end - max(0.0, e - hi)))
        return parts

    def remove_range(self, a, b):
        before, _, after = self._pieces(a, b)
        return replace(self, clips=tuple(before + after))

    def keep_range(self, a, b):
        return replace(self, clips=tuple(self._pieces(a, b)[1]))

    def remove_clip(self, i):
        return replace(self, clips=self.clips[:i] + self.clips[i + 1:])

    def move_clip(self, i, gap):
        """Move clip i to the gap before clip number `gap` (0..len)."""
        clips = list(self.clips)
        c = clips.pop(i)
        clips.insert(gap - 1 if gap > i else gap, c)
        return replace(self, clips=tuple(clips))

    def trim_clip(self, i, start=None, end=None):
        c = self.clips[i]
        if start is not None:
            c = replace(c, start=min(c.end - MIN_CLIP, max(0.0, c.source.snap(start))))
        if end is not None:
            c = replace(c, end=max(c.start + MIN_CLIP, min(c.source.duration, c.source.snap(end))))
        return replace(self, clips=self.clips[:i] + (c,) + self.clips[i + 1:])

    def use_audio(self, path, track):
        """Choose the audio track for every clip cut from this file."""
        return replace(self, clips=tuple(
            replace(c, audio=track) if c.source.path == path else c for c in self.clips))

    def merged(self):
        """Clips with splits that don't change anything joined back up."""
        out = []
        for c in self.clips:
            if out and out[-1].continues_into(c):
                out[-1] = replace(out[-1], end=c.end)
            else:
                out.append(c)
        return out

    # --- soundtrack ---

    @property
    def music_length(self):
        return sum(s.duration for s in self.songs)

    def song_at(self, t):
        """(song index, time within it) at timeline time t, or None if silent."""
        total = self.music_length
        if total <= 0 or t < 0 or (t >= total and not self.music_loop):
            return None
        t %= total
        for i, s in enumerate(self.songs):
            if t < s.duration:
                return i, t
            t -= s.duration
        return None

    def music_end(self):
        return self.duration if self.music_loop else min(self.duration, self.music_length)

    def music_gain(self, t):
        """Music volume at time t, including the fades."""
        end = self.music_end()
        fade = min(MUSIC_FADE, end / 4)
        if not self.music_fade or fade <= 0:
            return self.music_volume
        return self.music_volume * max(0.0, min(1.0, t / fade, (end - t) / fade))


@dataclass
class History:
    state: State = field(default_factory=State)
    past: list = field(default_factory=list)
    future: list = field(default_factory=list)

    def push(self, state):
        if state == self.state:
            return False
        self.past.append(self.state)
        self.future.clear()
        self.state = state
        return True

    def undo(self):
        if self.past:
            self.future.append(self.state)
            self.state = self.past.pop()

    def redo(self):
        if self.future:
            self.past.append(self.state)
            self.state = self.future.pop()


# --- project files -----------------------------------------------------------

class ProjectError(Exception):
    pass


def save_project(state, path):
    # Real paths on both sides, so links and short names can't lead astray
    base = os.path.realpath(os.path.dirname(os.path.abspath(path)))

    def ref(p):
        try:
            rel = os.path.relpath(os.path.realpath(p), base)
        except ValueError:      # another Windows drive
            rel = ""
        return {"path": p, "relative": rel.replace("\\", "/")}

    data = {
        "movimax": 1,
        "clips": [{**ref(c.source.path), "start": c.start, "end": c.end, "audio": c.audio}
                  for c in state.clips],
        "songs": [ref(s.path) for s in state.songs],
        **{k: v for k, v in asdict(replace(state, clips=(), songs=())).items()
           if k not in ("clips", "songs")},
    }
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    os.replace(tmp, path)


def load_project(path, probe, find=lambda missing: None):
    """Read a project. `probe(path)` returns a Source; `find(path)` is asked
    for the new location of a missing file and returns None to leave it out."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if data["movimax"] != 1:
            raise ProjectError("This project was made by a newer version of MoviMax.")
        entries = [*data["clips"], *data["songs"]]
        base = Path(os.path.abspath(path)).parent
        found = {}
        for e in entries:
            if e["path"] in found:
                continue
            near = base / e["relative"] if e["relative"] else None
            if near and near.is_file():
                where = os.path.normpath(near)
            elif os.path.isfile(e["path"]):
                where = e["path"]
            else:
                where = find(e["path"])
            found[e["path"]] = probe(where) if where else None
        clips = []
        for e in data["clips"]:
            s = found[e["path"]]
            if s and s.has_video:
                end = min(float(e["end"]), s.duration)
                if end - float(e["start"]) >= MIN_CLIP:
                    clips.append(Clip(s, float(e["start"]), end,
                                      min(int(e["audio"]), max(0, len(s.audio) - 1))))
        songs = [Song(found[e["path"]].path, found[e["path"]].duration)
                 for e in data["songs"] if found[e["path"]]]
        return State(tuple(clips), tuple(songs), float(data["clip_volume"]),
                     float(data["music_volume"]), bool(data["music_loop"]),
                     bool(data["music_fade"]))
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        raise ProjectError("This isn't a MoviMax project, or it is damaged.") from e
