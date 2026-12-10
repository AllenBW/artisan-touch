#
# ABOUT
# Tells beans going into the drum, or out of it, from a door opened or a fan set. Artisan marks CHARGE and DROP by
# itself at a break in the bean temperature (BT): the moment it turns from steady or rising to falling. That break
# looks the same for the first seconds whatever caused it. With an empty, hot drum BT falls some 10 to 30 °C when the
# door is opened or the fan is set to its top speed, and comes back; on 2026-12-09 that was marked as a CHARGE and
# saved as a roast of 52 seconds.
#
# What tells them apart is how far BT falls. In 43 saved roasts of this roaster (875 to 2100 g) BT had fallen 49 °C or
# more 20 s after every CHARGE above 130 °C, and 67 °C or more after 30 s; after a DROP it had fallen 32 °C or more
# after 20 s. So a break is a candidate only: it is marked, at the break (not at the moment it is confirmed), once BT
# has fallen far enough below the level it broke from, and it is dropped if BT turns back up or the time is over.
# The price is that the mark appears some 10 to 18 s after the beans went in or out, instead of 6.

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
from collections.abc import Sequence

CHARGE_FALL: Final[float] = 45.0 # °C below the level BT broke from: beans went in
DROP_FALL: Final[float] = 25.0 # °C below the level BT broke from: beans came out
CONFIRM_WINDOW_S: Final[float] = 30.0 # a break that has not fallen that far by then was something else
RECOVER: Final[float] = 3.0 # °C back up from the lowest reading since the break: it was something else
LEVEL_SAMPLES: Final[int] = 3 # the level BT broke from: the highest of the break's reading and this many before it


class BreakConfirm:
    """One kind of break (CHARGE or DROP): a candidate, confirmed or dropped by the readings that follow it."""

    def __init__(self, fall:float, window_s:float = CONFIRM_WINDOW_S) -> None:
        self.fall = fall
        self.window_s = window_s
        self.candidate:tuple[int, float, float]|None = None # index of the break, its time, the level BT broke from
        self.lowest = 0.0 # the lowest reading since
        self.dropped = 0 # candidates that turned out to be something else

    def pending(self) -> bool:
        return self.candidate is not None

    def clear(self) -> None:
        self.candidate = None

    def propose(self, index:int, times:Sequence[float], values:Sequence[float]) -> None:
        """A break was found at index of the readings so far."""
        if not times or not values:
            return
        index = max(0, min(index, len(times) - 1, len(values) - 1))
        level = max(values[max(0, index - LEVEL_SAMPLES):index + 1])
        self.candidate = (index, times[index], level)
        self.lowest = min(values[index:])

    def check(self, now:float, value:float, scale:float = 1.0) -> int|None:
        """With each reading after a candidate: the index of the break once BT has fallen far enough (it is a CHARGE,
        or a DROP), else None. scale: 1.8 for readings in °F."""
        if self.candidate is None:
            return None
        index, at, level = self.candidate
        self.lowest = min(self.lowest, value)
        if level - value >= self.fall * scale:
            self.candidate = None
            return index
        if not 0 <= now - at <= self.window_s or value - self.lowest >= RECOVER * scale:
            self.candidate = None
            self.dropped += 1
        return None
