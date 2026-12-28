# MoviMax

An easy video editor for Windows and Linux. Cut out the boring parts, keep the
good scenes, save a single clip, or string clips together over a soundtrack.
It opens most video formats and saves MP4.

## Start it

You need [Python](https://www.python.org/downloads/) 3.10 or newer. The first
start downloads everything else (Qt and FFmpeg) into this folder.

- **Windows:** double-click `MoviMax.cmd`. You can also drop videos onto it.
- **Linux:** run `./movimax.sh`. To put it in your application menu, run
  `./movimax.sh --add-to-menu`. On Kubuntu, Ubuntu or Debian, first run
  `sudo apt install python3-venv libva2 libva-drm2 libxcb-cursor0`.

## How to

**Cut out a boring part.** Add a movie. Go to where the boring part starts and
press `I`, go to where it ends and press `O`, then press `Delete`. The gap
closes by itself. Repeat, then *Export*.

**Save one clip.** Mark it with `I` and `O`, then press `E` (*Save part*). The
timeline stays as it was.

**Join clips.** Add several videos. Drag them on the timeline to reorder them,
and drag their edges to trim them.

**Add a soundtrack.** *Add music*, then set the volumes in the panel that
appears. Songs play one after another, and can repeat and fade.

Everything can be undone with `Ctrl+Z`, and your original files are never
changed. *Save project* keeps your cuts so you can carry on later.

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
| `Ctrl`+wheel | Zoom the timeline |

If a movie has several languages, right-click it on the timeline and choose
*Audio track*.

## Good to know

- Subtitles aren't carried into the exported video.
- In `.ts` files, jumping around in the preview is only approximate. Exports
  still cut exactly at the times shown.

## Code layout

```
video_editor.py        starts the app
movimax/
  project.py           the edit: clips, songs, undo, project files (no Qt)
  ffmpeg.py            reading files, thumbnails, keyframes, encoder detection
  export.py            making the MP4
  player.py            preview playback across cuts, with music
  timeline.py          the timeline widget
  window.py            main window, menus and shortcuts
  dialogs.py           export and shortcuts dialogs, soundtrack panel
  background.py        running slow work off the GUI thread
  icons.py             toolbar icons
tests/                 python -m unittest discover -t . tests
```

## License

[MIT](LICENSE). FFmpeg and Qt are downloaded separately under their own
licenses.
