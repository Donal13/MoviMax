#!/usr/bin/env bash
# Starts MoviMax. The first run downloads what it needs into .venv.
#
#   ./movimax.sh [videos or a project]
#   ./movimax.sh --add-to-menu         put MoviMax in the application menu
#   ./movimax.sh --remove-from-menu
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$HERE/.venv"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
ENTRY="$DATA/applications/MoviMax.desktop"
LIBRARIES="libegl1 libgl1 libpulse0 libva2 libva-drm2 libxcb-cursor0"
fail() { printf 'Error: %s\n' "$*" >&2; exit 1; }

case "${1:-}" in
    --add-to-menu)
        mkdir -p "$(dirname "$ENTRY")"
        cat > "$ENTRY" <<DESKTOP
[Desktop Entry]
Type=Application
Name=MoviMax
GenericName=Video Editor
Comment=Cut, join and add music to videos
Exec="$HERE/movimax.sh" %F
Icon=$HERE/movimax/movimax.svg
Terminal=false
Categories=AudioVideo;Video;AudioVideoEditing;
StartupWMClass=MoviMax
MimeType=video/mp4;video/x-matroska;video/quicktime;video/webm;video/x-msvideo;
DESKTOP
        echo "MoviMax is in your application menu. Keep this folder where it is."
        exit 0 ;;
    --remove-from-menu) rm -f "$ENTRY"; exit 0 ;;
esac

if ! cmp -s "$HERE/requirements.txt" "$VENV/installed.txt"; then
    echo "Setting up MoviMax. This happens once and takes a minute or two..."
    PYTHON="${PYTHON:-python3}"
    "$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 10))' \
        || fail "MoviMax needs Python 3.10 or newer."
    "$PYTHON" -m venv "$VENV" \
        || fail "couldn't create an environment. On Ubuntu or Debian: sudo apt install python3-venv"
    "$VENV/bin/python" -m pip install --quiet --disable-pip-version-check \
        -r "$HERE/requirements.txt" || fail "the download failed. Check your connection."
    if ! problem="$("$VENV/bin/python" -c 'import PyQt6.QtSvg, PyQt6.QtMultimediaWidgets' 2>&1)"; then
        printf '%s\n' "$problem" | tail -n 1 >&2
        fail "a system library is missing (see above). On Ubuntu or Debian, run this and try again:
  sudo apt install $LIBRARIES"
    fi
    cp "$HERE/requirements.txt" "$VENV/installed.txt"
    if command -v ldconfig >/dev/null && ! ldconfig -p | grep 'libxcb-cursor\.so' >/dev/null; then
        echo "Note: on an X11 session this also needs: sudo apt install libxcb-cursor0"
    fi
fi
exec "$VENV/bin/python" "$HERE/video_editor.py" "$@"
