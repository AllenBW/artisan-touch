#
# ABOUT
# The frame of the roast graph and the ends of its curves. Artisan draws a box around the graph, tick marks on it and
# the grid at one strength, all of it as strong as the curves are thin. With the colours of the display preset
# (touch_theme.GRAPH_PALETTE) this module takes the box and the tick marks away and leaves hairlines, so that what
# stands out is the roast. While recording, a dot is at the end of BT, ET and the rate of rise: that is now.
#
# With any other theme it draws nothing and the graph is Artisan's own.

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
from math import isfinite
from typing import Final, Any, cast, TYPE_CHECKING

import numpy
from matplotlib.collections import PathCollection

from artisanlib.touch_theme import GRAPH_PALETTE

if TYPE_CHECKING:
    from matplotlib.lines import Line2D # pylint: disable=unused-import
    from matplotlib.axes import Axes # pylint: disable=unused-import
    from artisanlib.canvas import tgraphcanvas # pylint: disable=unused-import

_log: Final[logging.Logger] = logging.getLogger(__name__)

TIP_ZORDER: Final[float] = 29 # over the curves, under the flags
TIP_SIZE: Final[float] = 46 # points squared


# the graph has the preset's colours: another theme keeps Artisan's own frame, ticks and labels
def own_colors(background:str) -> bool:
    return str(background).lower()[:7] in GRAPH_PALETTE['background']


# where a curve ends: its last point with a reading, None before there is one
def curve_tip(points:Any) -> tuple[float, float]|None:
    if len(points) == 0:
        return None
    x, y = float(points[-1][0]), float(points[-1][1])
    return (x, y) if isfinite(x) and isfinite(y) and y > -1 else None # -1: a lost reading


class GraphLook:
    """Quiet frame and grid through the canvas redraw hook, the dots at the ends of the curves through the live hook."""

    def __init__(self, qmc:'tgraphcanvas') -> None:
        self.qmc = qmc
        self.tips:list[tuple[str, PathCollection]] = [] # (the canvas's name of the curve, its dot), while recording
        qmc.redraw_hooks.append(self.draw)
        qmc.live_hooks.append(self.draw_live)

    def draw(self) -> None:
        qmc = self.qmc
        self.tips = []
        ax, delta_ax = qmc.ax, cast('Axes|None', qmc.delta_ax)
        if ax is None or not own_colors(qmc.palette['background']):
            return
        try:
            self.quiet_frame(ax, delta_ax)
            for guess in (qmc.l_ETprojection, qmc.l_BTprojection, qmc.l_DeltaETprojection, qmc.l_DeltaBTprojection):
                if guess is not None: # where a curve is heading: a trail of dots, not a line as wide as five
                    guess.set_linewidth(3)
                    guess.set_dashes((0.01, 2.6))
                    guess.set_dash_capstyle('round')
                    guess.set_alpha(0.6)
            for note in qmc.l_background_annotations: # the last roast's marks, quieter than this one's
                note.set_color(qmc.palette['ylabel'])
                if note.arrow_patch is not None:
                    note.arrow_patch.set_color(qmc.palette['ylabel'])
                    note.arrow_patch.set_alpha(0.35)
            if qmc.flagstart:
                self.add_tip(ax, 'l_temp1', qmc.ETcurve, qmc.palette['et'])
                self.add_tip(ax, 'l_temp2', qmc.BTcurve, qmc.palette['bt'])
                if delta_ax is not None:
                    self.add_tip(delta_ax, 'l_delta2', qmc.DeltaBTflag, qmc.palette['deltabt'])
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)

    # no box around the graph and no tick marks: the grid's lines lead from the numbers into the graph, those of the
    # time fainter than those of the temperature. The axes are named by artisanlib/axis_labels.py, not by a lone unit
    def quiet_frame(self, ax:'Axes', delta_ax:'Axes|None') -> None:
        muted = self.qmc.palette['ylabel']
        for side in ('left', 'right', 'top', 'bottom'):
            ax.spines[side].set_visible(False)
        for axes in (ax, delta_ax):
            if axes is not None:
                axes.tick_params(axis='both', which='both', length=0, pad=6, labelcolor=muted)
                axes.set_ylabel('')
        for line in ax.xaxis.get_gridlines():
            line.set_alpha(self.qmc.gridalpha * 0.5)

    def add_tip(self, ax:'Axes', curve:str, shown:bool, color:str) -> None:
        if not shown:
            return
        dot = ax.scatter([], [], s=TIP_SIZE, color=color, edgecolors=self.qmc.palette['background'], linewidths=1.6, zorder=TIP_ZORDER,
            animated=True) # drawn on each live update, not cached in the background
        dot.set_in_layout(False)
        self.tips.append((curve, dot))

    def draw_live(self) -> None:
        for curve, dot in self.tips:
            line:Line2D|None = getattr(self.qmc, curve, None)
            if line is None or not line.get_visible() or dot.axes is None:
                continue
            tip = curve_tip(numpy.asarray(line.get_xydata())[-1:])
            if tip is not None:
                dot.set_offsets([tip])
                dot.axes.draw_artist(dot)
