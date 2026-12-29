# MoviMax

An easy video editor for Windows and Linux. Cut out the boring parts, keep the
good scenes, save a single clip, or string clips together over a soundtrack.
It opens most video formats and saves MP4.

## Installing

**Windows:** download [MoviMax-0.2.0.msi](installers/MoviMax-0.2.0.msi) and open
it. It isn't signed, so Windows may say it protected your PC; choose *More info*,
then *Run anyway*. It needs no administrator: it installs for whoever is signed in.

**Linux:** download
[MoviMax-0.2.0-linux-x64.tar.gz](installers/MoviMax-0.2.0-linux-x64.tar.gz) and
unpack it. Open a terminal in the unpacked folder and run `./install.sh`. MoviMax
is then in your application menu. This needs no root and downloads nothing: it
installs for whoever is signed in.

- To update, do the same with the newer version.
- To remove it, run `~/.local/lib/movimax/install.sh --uninstall`.
- To try it without installing, run `./movimax` in the unpacked folder.

It needs 64-bit Windows 10 or 11, or a 64-bit Linux from 2021 or later (glibc
2.34, such as Ubuntu 22.04 or Debian 12).

## How to

**Cut out a boring part.** Add a movie. Go to where the boring part starts and
press `I`, go to where it ends and press `O`, then press `Delete`. The gap
closes by itself. Repeat, then *Export*.

**Remove the silences.** Press `Q` (*Quiet parts*). The quiet stretches light up on
the timeline; use the slider to say how quiet is quiet. Step through them with the
arrows, tick *Keep this one* where you want the pause, then *Remove them*. The
waveform under each clip shows where there is sound.

**Even out the sound.** Click a clip, then *Clip volume* to turn it down or mute it.

**Save one clip.** Mark it with `I` and `O`, then press `E` (*Save part*). The
timeline stays as it was.

**Join clips.** Add several videos. Drag them on the timeline to reorder them,
and drag their edges to trim them. *Edit > Duplicate* repeats a clip, and *File >
Add videos at the playhead* puts new ones in the middle.

**Add a soundtrack.** *Add music*, then set the volumes in the panel that
appears. Songs play one after another, and can repeat and fade.

Everything can be undone with `Ctrl+Z`, and your original files are never
changed. *Save project* keeps your cuts so you can carry on later. If MoviMax or
the computer stops before you saved, it offers your last edit at the next start.

## Exporting

| | Exact cuts | Fast |
| --- | --- | --- |
| Cuts | On the exact frame | Clips can start a few seconds early; the export window says how much |
| Picture | Compressed again, at a quality you choose | Untouched original |
| Speed | Depends on your computer; uses the graphics card if it can | About a minute for a full-length film |
| Works with | Any mix of videos | Clips from one H.264 or HEVC file (MP4, MOV, MKV) |

Clips of different sizes and frame rates can be mixed: they are fitted to the
most detailed one, with black bars where needed. HDR video is converted to
normal colours by *Exact cuts*.

## Keys

`F1` in the app shows the full list.

| Key | Action |
| --- | --- |
| `Space` | Play / pause |
| `←` `→` | One frame; with `Shift`, one second |
| `J` `L` | Ten seconds back / forward |
| `↑` `↓` | One minute back / forward |
| `Ctrl+←` `Ctrl+→` | Previous / next cut |
| `I` `O` | Mark the start / end (or `Shift`+drag on the timeline) |
| `Delete` | Remove the marked part, or the selected clip |
| `K` | Keep only the marked part |
| `E` | Save the marked part as its own video |
| `S` | Split at the playhead |
| `Q` | Find quiet parts |
| `M` | Mute the clip |
| `Ctrl+D` | Duplicate the marked part, or the selected clip |
| `Ctrl`+wheel | Zoom the timeline |

If a movie has several languages, right-click it on the timeline and choose
*Audio track*.

## Good to know

- Subtitles aren't carried into the exported video.
- Clips can be turned down, not up. To make a quiet clip stand out, turn the
  others down.
- In `.ts` files, jumping around in the preview is only approximate. Exports
  still cut exactly at the times shown.

## Running it from the source

You need [Python](https://www.python.org/downloads/) 3.10 or newer. The first
start downloads everything else (Qt and FFmpeg) into this folder.

- **Windows:** double-click `MoviMax.cmd`. You can also drop videos onto it.
- **Linux:** run `./movimax.sh`. On Kubuntu, Ubuntu or Debian, first run
  `sudo apt install python3-venv libva2 libva-drm2 libxcb-cursor0`.

To make the installers, run `python packaging/build.py`. The one for Linux can be
made on Windows too. They end up in `installers/`, which is stored with Git LFS.

## Code layout

```
video_editor.py        starts the app
movimax/
  project.py           the edit: clips, songs, undo, project files (no Qt)
  ffmpeg.py            reading files, thumbnails, keyframes, encoder detection
  export.py            making the MP4
  sound.py             the waveform and finding quiet parts
  recovery.py          the safety copy of unsaved edits
  player.py            preview playback across cuts, with music
  timeline.py          the timeline widget
  window.py            main window, menus and shortcuts
  dialogs.py           export and shortcuts dialogs, sound and quiet parts panels
  background.py        running slow work off the GUI thread
  icons.py             toolbar icons
packaging/             build.py makes the installers
tests/                 python -m unittest discover -t . tests
```

## License

[MIT](LICENSE). The installers also contain Python, PyQt6 (GPL 3), Qt (LGPL 3) and
FFmpeg (GPL 3), so as a whole they are under the GPL 3; see
[LICENCES.txt](packaging/LICENCES.txt).
