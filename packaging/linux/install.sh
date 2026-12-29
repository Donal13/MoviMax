#!/usr/bin/env bash
# Install, update or remove MoviMax for the current user. No root needed, and nothing is downloaded.
#
#   ./install.sh               install, or update an existing install
#   ./install.sh --uninstall   remove it (your projects and settings are kept)
#
# To try MoviMax without installing it, start ./movimax in this folder.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
DEST="$HOME/.local/lib/movimax"
LAUNCHER="$HOME/.local/bin/movimax"
DESKTOP="$DATA/applications/MoviMax.desktop"
ICON="$DATA/icons/hicolor/scalable/apps/movimax.svg"
MIME="$DATA/mime/packages/movimax.xml"

say()  { printf '%s\n' "$*"; }
fail() { printf 'Error: %s\n' "$*" >&2; exit 1; }

refresh_menus() {
    if command -v update-mime-database >/dev/null; then
        update-mime-database "$DATA/mime" >/dev/null 2>&1 || true
    fi
    if command -v update-desktop-database >/dev/null; then
        update-desktop-database "$DATA/applications" >/dev/null 2>&1 || true
    fi
    if command -v gtk-update-icon-cache >/dev/null; then
        gtk-update-icon-cache -f -t "$DATA/icons/hicolor" >/dev/null 2>&1 || true
    fi
    local tool
    for tool in kbuildsycoca6 kbuildsycoca5; do
        if command -v "$tool" >/dev/null; then
            "$tool" >/dev/null 2>&1 || true
            break
        fi
    done
}

[ "$(id -u)" -ne 0 ] || fail "run this as your normal user, not with sudo."

case "${1:-}" in
    "") ;;
    --uninstall)
        rm -rf "$DEST"
        rm -f "$LAUNCHER" "$DESKTOP" "$ICON" "$MIME"
        refresh_menus
        say "MoviMax has been removed. Your projects and settings are still there."
        exit 0 ;;
    -h|--help) sed -n '2,/^set /{/^set /d;s/^# \{0,1\}//;p;}' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) fail "unknown option: $1 (try --help)" ;;
esac

[ -x "$SRC/runtime/bin/movimax" ] || fail "run this from the unpacked MoviMax folder."
[ "$(uname -m)" = x86_64 ] || fail "this MoviMax is for 64-bit PCs (x86_64), and this is $(uname -m)."

# Python, Qt and FFmpeg come with MoviMax; these belong to the desktop.
QT="$(echo "$SRC"/runtime/lib/python3.*/site-packages/PyQt6)"
missing="$({ ldd "$QT"/Qt*.so "$QT"/Qt6/plugins/platforms/*.so "$QT"/Qt6/plugins/multimedia/*.so 2>&1 || true; } \
    | sed -n 's/^[[:space:]]*\(lib[^ ]*\) => not found.*/\1/p; s/.*version .\(GLIBC_[0-9.]*\). not found.*/\1/p' | sort -u | tr '\n' ' ')"
case "$missing" in
    "") ;;
    *GLIBC*) fail "this Linux is too old: MoviMax needs glibc 2.34 or newer, from 2021." ;;
    *) fail "these system libraries are missing: $missing
On Kubuntu, Ubuntu or Debian:
  sudo apt install libegl1 libgl1 libpulse0 libva2 libva-drm2 libwayland-cursor0 libwayland-egl1 libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libxcb-shape0 libxcb-xkb1 libxkbcommon-x11-0 libxrandr2" ;;
esac

# Copy beside the old version, check it, then swap
mkdir -p "$(dirname "$DEST")" "$(dirname "$LAUNCHER")" "$(dirname "$DESKTOP")" "$(dirname "$ICON")" "$(dirname "$MIME")"
rm -rf "$DEST.new"
mkdir "$DEST.new"
cp -r "$SRC/app" "$SRC/runtime" "$SRC/licences" "$SRC/movimax" "$SRC/install.sh" "$DEST.new/"
# Makes it start faster. It works without, too.
"$DEST.new/runtime/bin/movimax" -I -m compileall -q "$DEST.new/app" "$DEST.new/runtime/lib" >/dev/null 2>&1 || true
if ! problem="$("$DEST.new/movimax" --version 2>&1)"; then
    rm -rf "$DEST.new"
    say "$problem" >&2
    fail "MoviMax couldn't start (see above)."
fi
rm -rf "$DEST"
mv "$DEST.new" "$DEST"

ln -sf "$DEST/movimax" "$LAUNCHER"
cp "$SRC/movimax.svg" "$ICON"
cp "$SRC/movimax.xml" "$MIME"
# A full path works even if ~/.local/bin isn't on the desktop's PATH
while IFS= read -r line; do
    case "$line" in Exec=*) line="Exec=\"$DEST/movimax\" %F" ;; esac
    printf '%s\n' "$line"
done < "$SRC/MoviMax.desktop" > "$DESKTOP"
refresh_menus

say "MoviMax @VERSION@ is installed. Open it from the application menu."
say "You can delete this folder and the download. To remove MoviMax later: $DEST/install.sh --uninstall"
