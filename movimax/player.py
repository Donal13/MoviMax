"""Plays the timeline: hops between clips and keeps the music in step.

Two decks (media players) take turns. While one plays, the other waits, paused
on the first frame of the next clip, so cuts play without a pause.
"""

from PyQt6.QtCore import QObject, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
from PyQt6.QtMultimediaWidgets import QVideoWidget
from PyQt6.QtWidgets import QStackedWidget

from .project import State

Status = QMediaPlayer.MediaStatus
PREPARE_AHEAD = 5.0     # seconds before a cut to load the next clip
MUSIC_DRIFT = 0.3       # seconds the music may stray before it is moved


def audio_output(parent):
    """An audio output that can't freeze the app when its video closes.

    The first time anything disconnects from it, PyQt needs Python for a moment
    to see whether we handle that ourselves. Left alone, that first time is on
    Qt's audio thread, holding a lock of Qt's that we may be waiting for while
    we hold Python. PyQt remembers the answer, so get it over with here.
    """
    def nothing():
        pass
    output = QAudioOutput(parent)
    output.volumeChanged.connect(nothing)
    output.volumeChanged.disconnect(nothing)
    return output


class Deck(QObject):
    frame = pyqtSignal()
    failed = pyqtSignal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.view = QVideoWidget()
        self.audio = audio_output(self)
        self.media = QMediaPlayer(self)
        self.media.setAudioOutput(self.audio)
        self.media.setVideoOutput(self.view)
        self.media.mediaStatusChanged.connect(self._status)
        self.media.errorOccurred.connect(lambda _, text: self.failed.emit(text))
        self.view.videoSink().videoFrameChanged.connect(self._frame)
        self.clip = None
        self._path = None
        self._ready = False
        self._playing = False
        self._target = 0.0
        self._shown = None      # source time of the frame on screen
        self.ended = False

    def cue(self, clip, t):
        """Show source time t of this clip, and carry on playing if we were."""
        self.clip, self._target = clip, t
        self._shown, self.ended = None, False
        if clip.source.path != self._path:
            self._path, self._ready = clip.source.path, False
            self.media.setSource(QUrl.fromLocalFile(self._path))
        elif self._ready:
            self._apply()

    def unload(self):
        if self._path:
            self.media.stop()
            self.media.setSource(QUrl())
        self.clip = self._path = None
        self._ready = self._playing = False

    def play(self):
        self._playing = True
        if self._ready:
            self.media.play()

    def pause(self):
        self._playing = False
        if self._ready:
            self.media.pause()

    def _apply(self):
        self.media.pause()      # a stopped player ignores seeking
        if self.clip.audio != self.media.activeAudioTrack() and self.clip.source.audio:
            self.media.setActiveAudioTrack(self.clip.audio)
        # Qt shows the frame *before* an exact boundary, so aim mid-frame
        half = 0.5 / float(self.clip.source.fps)
        t = max(0.0, min(self._target + half, self.clip.source.duration - half))
        self.media.setPosition(round(t * 1000))
        if self._playing:
            self.media.play()

    def _status(self, status):
        if status in (Status.LoadedMedia, Status.BufferedMedia) and not self._ready and self._path:
            self._ready = True
            if self.clip:
                self._apply()
        elif status == Status.EndOfMedia:
            self.ended = True

    def _frame(self, frame):
        t = frame.startTime() / 1e6
        # Ignore frames still arriving from before the last jump
        if frame.isValid() and self._target - 0.1 <= t and (
                self._shown is not None or t < self._target + 5):
            self._shown = t
            self.frame.emit()

    def time(self):
        """Current source time. Frame times are exact; the player's own clock
        only fills in where the picture ends before the sound."""
        if self._shown is None:
            return self._target
        clock = self.media.position() / 1000
        return clock if clock - self._shown > 0.3 else self._shown


class Player(QObject):
    moved = pyqtSignal(float)
    playing_changed = pyqtSignal(bool)
    failed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.view = QStackedWidget()
        self.decks = [Deck(self), Deck(self)]
        for deck in self.decks:
            self.view.addWidget(deck.view)
            deck.frame.connect(self._tick)
            deck.failed.connect(self.failed)
        self.music = QMediaPlayer(self)
        self.music_out = audio_output(self)
        self.music.setAudioOutput(self.music_out)
        self.music.mediaStatusChanged.connect(self._music_status)
        self._song = None
        self.state = State()
        self.index = 0
        self.position = 0.0
        self.playing = False
        self.volume = 1.0
        self.rate = 1.0
        self._timer = QTimer(self, interval=15, timerType=Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)
        self._music_timer = QTimer(self, interval=250)
        self._music_timer.timeout.connect(self._sync_music)

    @property
    def deck(self):
        return self.decks[0]

    # --- controls ---

    def set_state(self, state, position=None):
        """Use an edited timeline, staying at (or going to) a position."""
        same_clips = [c.cut for c in state.clips] == [c.cut for c in self.state.clips]
        self.state = state
        if same_clips and state.clips and self.deck.clip:     # at most the volumes changed
            self.deck.clip = state.clips[min(self.index, len(state.clips) - 1)]
        self._apply_volume()
        if self._song and self._song not in (s.path for s in state.songs):
            self._close_song()
        if not state.clips:
            self.pause()
            for deck in self.decks:
                deck.unload()
        if not same_clips or position is not None:
            self.seek(self.position if position is None else position)
        elif self.playing:
            self._sync_music()

    def seek(self, t):
        t = max(0.0, min(t, self.state.duration))
        self.position = t
        found = self.state.locate(t)
        if found:
            self.index, src = found
            clip = self.state.clips[self.index]
            if t >= self.state.duration:        # rest on the last frame
                src = clip.end - 1 / float(clip.source.fps)
            self.deck.cue(clip, max(clip.start, src))
            self._apply_volume()
            if self.playing:
                self._sync_music()
        self.moved.emit(t)

    def peek(self, clip, t):
        """Show one frame of a clip without moving the playhead."""
        self.pause()
        self.deck.cue(clip, min(t, clip.source.duration))

    def play(self):
        if not self.state.clips or self.playing:
            return
        if self.position >= self.state.duration - 0.05:
            self.seek(0)
        self.playing = True
        self.deck.play()
        self._timer.start()
        self._sync_music()
        self._music_timer.start()
        self.playing_changed.emit(True)

    def pause(self):
        if not self.playing:
            return
        self.playing = False
        self._timer.stop()
        self._music_timer.stop()
        self.deck.pause()
        self.music.pause()
        self.playing_changed.emit(False)

    def toggle(self):
        self.pause() if self.playing else self.play()

    def set_volume(self, volume):
        self.volume = volume
        self._apply_volume()

    def set_rate(self, rate):
        self.rate = rate
        for player in (*(d.media for d in self.decks), self.music):
            player.setPlaybackRate(rate)

    def _apply_volume(self):
        for deck in self.decks:
            gain = deck.clip.gain if deck.clip else 1.0
            deck.audio.setVolume(self.volume * self.state.clip_volume * gain)
        self.music_out.setVolume(self.volume * self.state.music_gain(self.position))

    # --- while playing ---

    def _tick(self):
        if not self.playing or self.index >= len(self.state.clips):
            return
        clip = self.state.clips[self.index]
        t = self.deck.time()
        left = clip.end - t
        if left < 0.004 or self.deck.ended:
            self._next_clip()
            return
        self.position = self.state.starts()[self.index] + max(0.0, t - clip.start)
        if left < PREPARE_AHEAD * self.rate:
            self._prepare_next()
        self.moved.emit(self.position)

    def _upcoming(self):
        """The next clip, or None if there isn't one."""
        i = self.index + 1
        return self.state.clips[i] if i < len(self.state.clips) else None

    def _prepare_next(self):
        clip = self._upcoming()
        waiting = self.decks[1]
        if clip and clip != waiting.clip and not self.deck.clip.continues_into(clip):
            waiting.pause()
            waiting.cue(clip, clip.start)
            self._apply_volume()

    def _next_clip(self):
        clip = self._upcoming()
        if clip is None:
            self.pause()
            self.seek(self.state.duration)
            return
        previous = self.state.clips[self.index]
        self.index += 1
        self.position = self.state.starts()[self.index]
        if previous.continues_into(clip) and not self.deck.ended:
            self.deck.clip = clip       # a split with nothing removed: just keep going
        else:
            self._prepare_next_as(clip)
            self.decks.reverse()
            self.view.setCurrentWidget(self.deck.view)
            self.deck.play()
            self.decks[1].pause()
            self.decks[1].clip = None   # it has moved on from where it was cued
        self._apply_volume()
        self.moved.emit(self.position)


    def _prepare_next_as(self, clip):
        if self.decks[1].clip != clip:
            self.decks[1].cue(clip, clip.start)

    # --- music ---

    def _sync_music(self):
        found = self.state.song_at(self.position) if self.playing else None
        if found is None:
            self.music.pause()
            return
        self.music_out.setVolume(self.volume * self.state.music_gain(self.position))
        song, t = self.state.songs[found[0]], found[1]
        if song.path != self._song:
            self._song = song.path
            self.music.setSource(QUrl.fromLocalFile(song.path))
            return                      # _music_status carries on once it has loaded
        if self.music.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            self.music.play()
        if abs(self.music.position() / 1000 - t) > MUSIC_DRIFT * max(1.0, self.rate):
            self.music.setPosition(round(t * 1000))

    def _music_status(self, status):
        if status == Status.LoadedMedia and self.playing:
            self._sync_music()

    def shut_down(self):
        self.pause()
        for deck in self.decks:
            deck.unload()
        self._close_song()

    def _close_song(self):
        """Let go of the file, so that Windows allows it to be moved or deleted."""
        self._song = None
        self.music.stop()
        self.music.setSource(QUrl())
