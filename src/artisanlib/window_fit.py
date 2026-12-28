#
# ABOUT
# No window is ever larger than the screen or partly off it. A dialog that grew with what it shows (a long roast plan
# in the roast setup) had its buttons below the bottom of the screen: it could be neither confirmed nor closed by
# touch. Every window of the app that is shown or resized is checked: one that does not fit the screen's available
# area (the screen without the taskbar) is made as large as fits, and one that reaches over an edge is moved inside.
#
# A window whose content asks for more than the screen has is still made to fit: its minimum size is given up, so its
# content is squeezed rather than cut off with its buttons out of reach. Dialogs with long texts scroll them
# (artisanlib/roast_assist.py), so that this is the last resort and not the rule.
#
# Left alone: maximized, full-screen and minimized windows (the system places them, a maximized one reaches a few
# pixels over the edges on purpose), and menus, tooltips and other popups (Qt keeps those on the screen itself).

# LICENSE
# This program or module is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

import logging
from typing import Final, override

from PyQt6.QtCore import Qt, QObject, QEvent, QRect, QTimer
from PyQt6.QtWidgets import QApplication, QLayout, QWidget

_log: Final[logging.Logger] = logging.getLogger(__name__)

_LEFT_ALONE: Final = Qt.WindowState.WindowMaximized | Qt.WindowState.WindowFullScreen | Qt.WindowState.WindowMinimized
_POPUPS: Final = {Qt.WindowType.Popup, Qt.WindowType.ToolTip, Qt.WindowType.SplashScreen, Qt.WindowType.Desktop}


def placed(frame:QRect, available:QRect) -> QRect:
    """Where a window with this frame (its outer rectangle, title bar included) belongs on a screen with this available
    area: no larger than it, and wholly inside it. The frame itself if it already is."""
    width, height = min(frame.width(), available.width()), min(frame.height(), available.height())
    x = min(max(frame.x(), available.x()), available.x() + available.width() - width)
    y = min(max(frame.y(), available.y()), available.y() + available.height() - height)
    return QRect(x, y, width, height)


def fit(window:QWidget) -> bool:
    """Makes the window fit its screen and lie inside it. True if it had to be changed."""
    if not window.isVisible() or not window.isWindow() or window.windowState() & _LEFT_ALONE or window.windowType() in _POPUPS:
        return False
    screen = window.screen() or QApplication.primaryScreen()
    if screen is None:
        return False
    available = screen.availableGeometry()
    frame, inner = window.frameGeometry(), window.geometry()
    target = placed(frame, available)
    if target == frame:
        return False
    if target.size() != frame.size():
        # what the frame adds around the window's own area (title bar, borders)
        width = target.width() - (frame.width() - inner.width())
        height = target.height() - (frame.height() - inner.height())
        if window.minimumSizeHint().width() > width or window.minimumSizeHint().height() > height \
                or window.minimumWidth() > width or window.minimumHeight() > height:
            layout = window.layout()
            if layout is not None:
                layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
            window.setMinimumSize(0, 0)
        window.resize(max(1, width), max(1, height))
    window.move(target.topLeft())
    _log.info('window %s (%s) fitted to the screen: %s -> %s', window.objectName() or type(window).__name__,
        window.windowTitle(), frame.getRect(), target.getRect())
    return True


class WindowFit(QObject): # pyright: ignore[reportGeneralTypeIssues]
    """Checks every window of the application as it is shown and as its size changes."""

    def __init__(self, app:QApplication) -> None:
        super().__init__(app)
        self.pending:set[QWidget] = set()
        app.installEventFilter(self)

    @override
    def eventFilter(self, obj:QObject|None, event:QEvent|None) -> bool: # pylint: disable=invalid-name
        if event is not None and event.type() in {QEvent.Type.Show, QEvent.Type.Resize} and isinstance(obj, QWidget) and obj.isWindow() \
                and obj not in self.pending:
            # once the event is through: the window has its frame and its final size by then
            self.pending.add(obj)
            QTimer.singleShot(0, lambda window=obj: self.check(window))
        return False

    def check(self, window:QWidget) -> None:
        self.pending.discard(window)
        try:
            fit(window)
        except RuntimeError: # the window was deleted meanwhile
            pass
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)


def install(app:QApplication) -> WindowFit:
    return WindowFit(app)
