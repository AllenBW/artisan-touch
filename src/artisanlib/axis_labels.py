#
# ABOUT
# Says what the axes of the roast graph are. Artisan labels them with a unit alone ('C', 'mins', 'C/min'), and not at
# all while a roast is recorded, which is when the graph is read. The fan and the drum steps have no scale: they are
# drawn in a band of the temperature axis of their own.
#
# This module writes on the graph, inside its frame, so that the room of the curves stays what it is and nothing
# Artisan does with its own axis labels (it uses the one under the graph for messages) takes them away:
#   - along the left edge, what the left axis is: the temperature, its unit, and the curves read on it
#   - along the right edge, the same for the right axis: the rate of rise
#   - at the bottom, the time axis
#   - at the left of the band of the fan and drum steps, a scale of its own in Hz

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
from typing import Final, Any, TYPE_CHECKING
from collections.abc import Callable, Sequence

from matplotlib.text import Text
from matplotlib.transforms import blended_transform_factory

if TYPE_CHECKING:
    from artisanlib.canvas import tgraphcanvas # pylint: disable=unused-import

_log: Final[logging.Logger] = logging.getLogger(__name__)

LABEL_ZORDER: Final[float] = 30 # over the curves: a label is read, the bit of curve under it is not missed
STEP_MODES: Final[frozenset[int]] = frozenset({2, 3, 4}) # the event display modes that draw the fan and the drum as steps


def scale_values(top:int) -> list[int]:
    """The values named on the scale of the fan and drum steps: none, half and all of the highest speed there is a
    button for (a round half: 120 -> 0, 60, 120; 50 -> 0, 25, 50)."""
    if top <= 0:
        return []
    return [0, top // 2, top]


def step_position(value:float, clamped:bool, bars:Sequence[float]) -> float|None:
    """Where a fan or drum value is drawn on the temperature axis, as Artisan places its event steps: at the value
    itself if the events are clamped to the temperature scale, else in the band given by the first two event
    positions. None where there is no band."""
    if clamped:
        return float(value)
    if len(bars) < 2 or bars[1] == bars[0]:
        return None
    return float(value) * (bars[1] - bars[0]) + bars[0]


class AxisLabels:
    """Writes the labels through the canvas redraw hook. top: the highest speed the panel has a button for."""

    def __init__(self, qmc:'tgraphcanvas', top:Callable[[], int]) -> None:
        self.qmc = qmc
        self.top = top
        self.labels:list[Text] = [] # as last drawn
        qmc.redraw_hooks.append(self.draw)

    def draw(self) -> None:
        qmc = self.qmc
        self.labels = []
        ax = qmc.ax
        if ax is None or getattr(qmc, 'designerflag', False) or getattr(qmc, 'wheelflag', False):
            return
        try:
            ink, paper = qmc.palette['text'], qmc.palette['background']
            unit = '°F' if qmc.mode == 'F' else '°C'
            box:dict[str, Any] = {'boxstyle': 'round,pad=0.25', 'facecolor': paper, 'edgecolor': 'none', 'alpha': 0.8}
            def write(x:float, y:float, text:str, **how:Any) -> None:
                self.labels.append(ax.text(x, y, text, transform=ax.transAxes, fontsize='medium', fontweight='bold', color=ink,
                    zorder=LABEL_ZORDER, bbox=box, **how))
            write(0.004, 0.42, f'TEMPERATURE ({unit}) · BT, ET', rotation=90, ha='left', va='center')
            if qmc.delta_ax is not None and (qmc.DeltaBTflag or qmc.DeltaETflag):
                write(0.996, 0.42, f'RATE OF RISE ({unit}/min) · ΔBT', rotation=90, ha='right', va='center')
            write(0.5, 0.006, 'TIME SINCE CHARGE (min)', ha='center', va='bottom')
            # the scale of the fan and drum steps, where they are drawn as steps
            shown = any(qmc.showEtypes[:2]) and qmc.eventsshowflag and qmc.eventsGraphflag in STEP_MODES
            low, high = ax.get_ylim()
            trans = blended_transform_factory(ax.transAxes, ax.transData)
            placed = [(v, step_position(v, bool(qmc.clampEvents), qmc.eventpositionbars)) for v in scale_values(self.top())] if shown else []
            ticks = [(v, y) for v, y in placed if y is not None and low <= y <= high]
            for n, (v, y) in enumerate(ticks):
                mark = ax.axhline(y, xmin=0.022, xmax=0.03, color=ink, linewidth=1.2, alpha=0.8, zorder=LABEL_ZORDER)
                mark.set_in_layout(False)
                last = n == len(ticks) - 1
                self.labels.append(ax.text(0.032, y, f'{v} Hz · FAN, DRUM' if last else f'{v}', transform=trans, fontsize='small',
                    fontweight='bold', color=ink, ha='left', va='center', zorder=LABEL_ZORDER, bbox=box))
            for label in self.labels:
                label.set_in_layout(False) # the graph keeps its room
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
