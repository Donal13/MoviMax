"""Built-in line icons, rendered from inline SVG and tinted from the palette.

Bundling the icons (rather than relying on the desktop icon theme) keeps the
toolbar identical on every platform and guarantees contrast against the dark
application palette. Icons render lazily at whatever size and device pixel
ratio Qt asks for, so they stay crisp on HiDPI screens.
"""

from pathlib import Path

from PyQt6.QtCore import QByteArray, QRectF, Qt
from PyQt6.QtGui import QColor, QGuiApplication, QIcon, QIconEngine, QImage, QPainter, QPalette, QPixmap

try:
    from PyQt6.QtSvg import QSvgRenderer
except ImportError:  # QtSvg missing: actions fall back to text labels
    QSvgRenderer = None

_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        'stroke="{c}" stroke-width="1.7" stroke-linecap="round" '
        'stroke-linejoin="round">{body}</svg>')

# 24×24 line drawings; "{c}" is replaced by the tint colour.
_ICONS = {
    "open": '<path d="M4 19V6a1 1 0 0 1 1-1h4.5l2 2H18a1 1 0 0 1 1 1v2"/><path d="M4 19l2.6-7.3a1 1 0 0 1 .9-.7H21l-2.7 7.3a1 1 0 0 1-.9.7z"/>',
    "save": '<path d="M5 4h11l3 3v12a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1z"/><path d="M8 4v5h7V4M8 20v-6h8v6"/>',
    "undo": '<path d="M9 13.5L4.5 9 9 4.5"/><path d="M4.5 9H15a4.5 4.5 0 0 1 0 9h-4"/>',
    "redo": '<path d="M15 13.5L19.5 9 15 4.5"/><path d="M19.5 9H9a4.5 4.5 0 0 0 0 9h4"/>',
    "zoom_in": '<circle cx="10.5" cy="10.5" r="6.5"/><path d="M20 20l-4.9-4.9M10.5 8v5M8 10.5h5"/>',
    "zoom_out": '<circle cx="10.5" cy="10.5" r="6.5"/><path d="M20 20l-4.9-4.9M8 10.5h5"/>',
    "zoom_fit": '<path d="M4 8.5V5a1 1 0 0 1 1-1h3.5M15.5 4H19a1 1 0 0 1 1 1v3.5M20 15.5V19a1 1 0 0 1-1 1h-3.5M8.5 20H5a1 1 0 0 1-1-1v-3.5"/><rect x="8" y="8.5" width="8" height="7" rx="1"/>',
    "prev": '<path d="M14.5 18l-6-6 6-6"/>',
    "next": '<path d="M9.5 18l6-6-6-6"/>',
    "first": '<path d="M17 18l-6-6 6-6M7 6v12"/>',
    "last": '<path d="M7 18l6-6-6-6M17 6v12"/>',
    "trash": '<path d="M4 7h16M10 3.5h4M6.5 7l.9 12.1a1 1 0 0 0 1 .9h7.2a1 1 0 0 0 1-.9L17.5 7M10 11v5.5M14 11v5.5"/>',
    "check": '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    "close": '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>',
    "keyboard": '<rect x="2.5" y="6" width="19" height="12" rx="1.5"/><path d="M6 9.8v.01M9.3 9.8v.01M12.6 9.8v.01M15.9 9.8v.01M18 9.8v.01M8 14.2h8"/>',
    "new": '<path d="M14 3.5H7a1 1 0 0 0-1 1v15a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1V7.5z"/><path d="M14 3.5v4h4M12 11v6M9 14h6"/>',
    "arrow_up": '<path d="M12 19V5M6 11l6-6 6 6"/>',
    "arrow_down": '<path d="M12 5v14M6 13l6 6 6-6"/>',
    "folder": '<path d="M4 18V6a1 1 0 0 1 1-1h4.5l2 2H19a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1z"/>',
    "add_video": '<rect x="3" y="5" width="18" height="14" rx="1.5"/><path d="M12 9v6M9 12h6"/>',
    "music": '<path d="M9 17.5V5.5l10-2v12"/><circle cx="6.5" cy="17.5" r="2.5"/><circle cx="16.5" cy="15.5" r="2.5"/>',
    "split": '<path d="M12 3v18" stroke-dasharray="2.4 2.4"/><path d="M8.5 7H4v10h4.5M15.5 7H20v10h-4.5"/>',
    "mark_in": '<path d="M7 4v16"/><path d="M7 5h9l-3 3.5 3 3.5H7" fill="{c}"/>',
    "mark_out": '<path d="M17 4v16"/><path d="M17 5H8l3 3.5L8 12h9" fill="{c}"/>',
    "keep": '<path d="M7 4H4v16h3M17 4h3v16h-3"/><rect x="8.5" y="8" width="7" height="8" fill="{c}"/>',
    "save_clip": '<path d="M7 4H4v16h3M17 4h3v16h-3M12 7v9M8.5 12.5L12 16l3.5-3.5"/>',
    "export": '<path d="M12 15V4M7.5 8.5L12 4l4.5 4.5M4.5 14v5a1 1 0 0 0 1 1h13a1 1 0 0 0 1-1v-5"/>',
    "play": '<path d="M7.5 5v14l11-7z" fill="{c}"/>',
    "pause": '<path d="M8.5 5.5v13M15.5 5.5v13" stroke-width="3.4"/>',
    "volume": '<path d="M4 9.5v5h3.5L12 18.5v-13L7.5 9.5z"/><path d="M15.5 9a4.2 4.2 0 0 1 0 6M18 6.5a7.7 7.7 0 0 1 0 11"/>',
    "quiet": '<path d="M3 12h1.5l1.5-5 2.5 11 2-6h3.5" /><path d="M14 12h7" stroke-dasharray="1.6 2.6"/><path d="M14 7v10M21 7v10"/>',
    "muted": '<path d="M4 9.5v5h3.5L12 18.5v-13L7.5 9.5z"/><path d="M15.5 9.5l5 5M20.5 9.5l-5 5"/>',
}


def _tint(mode):
    pal = QGuiApplication.palette()
    if mode == QIcon.Mode.Disabled:
        base = pal.color(QPalette.ColorGroup.Active, QPalette.ColorRole.WindowText)
        bg = pal.color(QPalette.ColorGroup.Active, QPalette.ColorRole.Window)
        # Halfway between text and background reads as "unavailable" on any theme
        return QColor((base.red() + bg.red()) // 2, (base.green() + bg.green()) // 2,
                      (base.blue() + bg.blue()) // 2)
    if mode in (QIcon.Mode.Active, QIcon.Mode.Selected):
        return pal.color(QPalette.ColorRole.HighlightedText)
    return pal.color(QPalette.ColorRole.WindowText)


class _SvgIconEngine(QIconEngine):

    def __init__(self, body):
        super().__init__()
        self._body = body
        self._cache = {}

    def _render(self, size, mode, scale):
        color = _tint(mode)
        key = (size.width(), size.height(), mode, scale, color.rgba())
        pm = self._cache.get(key)
        if pm is None:
            svg = _SVG.format(c=color.name(), body=self._body.replace("{c}", color.name()))
            renderer = QSvgRenderer(QByteArray(svg.encode()))
            img = QImage(max(1, round(size.width() * scale)), max(1, round(size.height() * scale)),
                         QImage.Format.Format_ARGB32_Premultiplied)
            img.fill(Qt.GlobalColor.transparent)
            painter = QPainter(img)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            renderer.render(painter, QRectF(0, 0, img.width(), img.height()))
            painter.end()
            pm = QPixmap.fromImage(img)
            pm.setDevicePixelRatio(scale)
            self._cache[key] = pm
        return pm

    def paint(self, painter, rect, mode, state):
        scale = painter.device().devicePixelRatioF() if painter.device() else 1.0
        painter.drawPixmap(rect, self._render(rect.size(), mode, scale))

    def pixmap(self, size, mode, state):
        return self._render(size, mode, 1.0)

    def scaledPixmap(self, size, mode, state, scale):
        return self._render(size, mode, scale)

    def clone(self):
        return _SvgIconEngine(self._body)


_icon_cache = {}


def icon(name):
    """Return the named built-in icon (a null QIcon if unavailable)."""
    if name not in _icon_cache:
        body = _ICONS.get(name)
        if body is None or QSvgRenderer is None:
            _icon_cache[name] = QIcon()
        else:
            _icon_cache[name] = QIcon(_SvgIconEngine(body))
    return _icon_cache[name]


def app_icon():
    """The MoviMax application icon."""
    result = QIcon()
    if QSvgRenderer is not None:
        renderer = QSvgRenderer(str(Path(__file__).with_name("movimax.svg")))
        for size in (16, 24, 32, 48, 64, 128, 256):
            pm = QPixmap(size, size)
            pm.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pm)
            renderer.render(painter)
            painter.end()
            result.addPixmap(pm)
    return result
