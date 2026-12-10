#
# ABOUT
# A button for what must not happen by a slip of the finger: while its guard says so it acts only when the finger
# stays on it for HOLD_MS, and a tap does nothing but say that it has to be held. Without the guard it is a button
# like any other. Used for Stop (fan, drum) while beans are in the drum, and for undoing a roast mark.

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

from typing import Final
from collections.abc import Callable

from PyQt6.QtCore import QTimer, pyqtSignal
from PyQt6.QtWidgets import QPushButton

HOLD_MS: Final[int] = 700 # long enough not to happen in passing, short enough not to be given up on


class HoldButton(QPushButton):
    """acted: the button did its thing (a tap, or with the guard a hold). let_go: it was tapped where a hold is
    needed."""

    acted = pyqtSignal()
    let_go = pyqtSignal()

    def __init__(self, text:str = '') -> None:
        super().__init__(text)
        self.needs_hold:Callable[[], bool] = lambda: False
        self.holding = False # the press under way needs a hold
        self.done = False # and has been held long enough
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(HOLD_MS)
        self.timer.timeout.connect(self.held)
        self.pressed.connect(self.on_pressed)
        self.released.connect(self.on_released)
        self.clicked.connect(self.on_clicked)

    def on_pressed(self) -> None:
        self.done = False
        self.holding = bool(self.needs_hold())
        if self.holding:
            self.timer.start()

    def held(self) -> None:
        if self.isDown() and self.holding and not self.done:
            self.done = True
            self.acted.emit() # while the finger is still down: the screen answers, and the finger can go

    def on_released(self) -> None:
        self.timer.stop()
        if self.holding and not self.done:
            self.let_go.emit()

    def on_clicked(self) -> None:
        if not self.holding:
            self.acted.emit()
