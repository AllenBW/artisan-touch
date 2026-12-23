#
# ABOUT
# The stages of a roast on the graph, to be seen at a glance. Artisan marks DRY END, first crack and DROP with a short
# line and a small text on the curve, which is easy to miss. This module adds, for each of those marks, a line over the
# whole height of the graph and a flag at its top: a filled tab with the mark's name, its time after CHARGE and the bean
# temperature, in the colour of the stage that starts there, which is also the colour of the button that made it. Behind
# each stage that is over the graph has a breath of that stage's colour. While recording, a strip under the element lanes names the stages
# (DRYING, MAILLARD, DEVELOPMENT), each in a colour of its own, the one under way growing with the roast. After the
# recording Artisan's own phases bar says the same, with its statistics.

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
from typing import Final, TYPE_CHECKING
from collections.abc import Sequence

from matplotlib.artist import Artist
from matplotlib.patches import Rectangle
from matplotlib.text import Text
from matplotlib.transforms import blended_transform_factory

from artisanlib.bean_plans import mmss
from artisanlib.element_lanes import LANE_GAP, LANE_ZORDER, ElementLanes
from artisanlib.touch_theme import STAGE_COLORS, on_color

if TYPE_CHECKING:
    from artisanlib.canvas import tgraphcanvas # pylint: disable=unused-import

_log: Final[logging.Logger] = logging.getLogger(__name__)

MARK_NAMES: Final[tuple[tuple[int, str], ...]] = ((1, 'DRY END'), (2, 'FIRST CRACK'), (4, '2ND CRACK'), (6, 'DROP')) # index in timeindex, name
# a mark's flag has the colour of the stage it starts, as the button that makes it; the last one the graph's text colour
FLAG_COLORS: Final[dict[str, str]] = {'DRY END': STAGE_COLORS['MAILLARD'], 'FIRST CRACK': STAGE_COLORS['DEVELOPMENT'], '2ND CRACK': '#7a4226'}
TINT: Final[float] = 0.05 # how much of its stage's colour the graph has between two marks
STRIP_HEIGHT: Final[float] = 0.024 # of the graph's height
FLAG_SPACE: Final[float] = 0.068 # of the graph's width: two flags nearer than this do not fit side by side
FLAG_ROW: Final[float] = 0.05 # of the graph's height: a flag that does not fit beside the one before goes this much lower
FLAG_ROWS: Final[int] = 3
FLAG_ZORDER: Final[float] = 31 # above the curves and their labels: a flag is read first

Mark = tuple[str, float, float, float|None] # name, where on the time axis, seconds after CHARGE, BT there
Stage = tuple[str, float, float|None] # name, start and end on the time axis (None: under way)


def marks(timex:Sequence[float], bt:Sequence[float], timeindex:Sequence[int]) -> list[Mark]:
    """The marks of a roast that end a stage, in the order of MARK_NAMES; none before CHARGE."""
    if len(timeindex) < 7 or not 0 <= timeindex[0] < len(timex):
        return []
    charge = timex[timeindex[0]]
    result:list[Mark] = []
    for i, name in MARK_NAMES:
        idx = timeindex[i]
        if 0 < idx < len(timex):
            temp = bt[idx] if idx < len(bt) and bt[idx] is not None and bt[idx] != -1 else None
            result.append((name, timex[idx], timex[idx] - charge, temp))
    return result


def stages(timex:Sequence[float], timeindex:Sequence[int]) -> list[Stage]:
    """The stages of a roast from its marks: drying from CHARGE, Maillard from DRY END, development from first crack,
    each until the next mark made (a mark left out makes the stage before it longer) and the last one under way until
    DROP."""
    if len(timeindex) < 7 or not 0 <= timeindex[0] < len(timex):
        return []
    def at(i:int) -> float|None:
        return timex[timeindex[i]] if 0 < timeindex[i] < len(timex) else None
    charge, dry, fcs, drop = timex[timeindex[0]], at(1), at(2), at(6)
    result:list[Stage] = [('DRYING', charge, dry if dry is not None else (fcs if fcs is not None else drop))]
    if dry is not None:
        result.append(('MAILLARD', dry, fcs if fcs is not None else drop))
    if fcs is not None:
        result.append(('DEVELOPMENT', fcs, drop))
    return result


def flag_rows(positions:Sequence[float], space:float = FLAG_SPACE, rows:int = FLAG_ROWS) -> list[int]:
    """The row of each flag (0: the top one), so that two flags nearer than space are not in the same row: second crack
    right after first crack, or a short roast. positions: where each flag is, as a share of the graph's width, left to
    right. With more flags in one place than there are rows, the row used longest ago is taken again."""
    last:list[float|None] = [None] * rows
    result:list[int] = []
    for position in positions:
        row = next((r for r in range(rows) if last[r] is None or position - (last[r] or 0.0) >= space), None)
        if row is None:
            row = min(range(rows), key=lambda r: last[r] or 0.0)
        last[row] = position
        result.append(row)
    return result


class StageMarks:
    """Draws the flags of the marks and the strip of the stages through the canvas redraw and live hooks."""

    def __init__(self, qmc:'tgraphcanvas', lanes:ElementLanes) -> None:
        self.qmc = qmc
        self.lanes = lanes
        self.artists:list[Artist] = []
        self.flags:list[Text] = [] # one per mark
        self.bars:list[tuple[str, Rectangle]] = [] # (stage, its part of the strip), while recording
        self.open_bar:tuple[Rectangle, float, Text]|None = None # the stage under way: (bar, start, its name)
        self.drawn:tuple[int, ...] = () # the marks as last drawn
        qmc.redraw_hooks.append(self.draw)
        qmc.live_hooks.append(self.draw_live)

    # a mark made since the last drawing: flags and strip again, without a full redraw (called with each refresh of the
    # roast assist, outside the canvas's own drawing)
    def check(self) -> None:
        if self.qmc.flagstart and tuple(self.qmc.timeindex) != self.drawn: # otherwise the next redraw has them
            self.update()

    def update(self) -> None:
        for a in self.artists:
            try:
                a.remove()
            except Exception: # pylint: disable=broad-except
                pass # gone with the last redraw
        self.draw()
        if self.qmc.ax is not None:
            self.qmc.updateBackground()

    def draw(self) -> None:
        qmc = self.qmc
        self.artists, self.flags, self.bars, self.open_bar = [], [], [], None
        self.drawn = tuple(qmc.timeindex)
        ax = qmc.ax
        if ax is None or not qmc.timex:
            return
        try:
            trans = blended_transform_factory(ax.transData, ax.transAxes)
            top = self.lanes.bottom() - LANE_GAP
            for name, start, end in stages(qmc.timex, qmc.timeindex): # a breath of its colour behind each stage that is over
                if end is not None:
                    tint = ax.axvspan(start, end, facecolor=STAGE_COLORS[name], edgecolor='none', alpha=TINT, zorder=0.1)
                    tint.set_in_layout(False)
                    self.artists.append(tint)
            if qmc.flagstart: # the strip of the stages, right under the element lanes
                y = top - STRIP_HEIGHT
                last = qmc.timex[-1]
                for name, start, end in stages(qmc.timex, qmc.timeindex):
                    bar = Rectangle((start, y), max(0.0, (end if end is not None else last) - start), STRIP_HEIGHT, transform=trans,
                        facecolor=STAGE_COLORS[name], edgecolor='none', alpha=0.9, zorder=LANE_ZORDER)
                    if end is None:
                        bar.set_animated(True) # grows on each live update, not cached in the background
                    ax.add_patch(bar)
                    label = ax.text(start, y + STRIP_HEIGHT / 2, f' {name}', transform=trans, ha='left', va='center', fontsize='x-small',
                        fontweight='bold', color=on_color(STAGE_COLORS[name]), zorder=LANE_ZORDER + 0.2, clip_on=True)
                    if end is None:
                        self.open_bar = (bar, start, label)
                    self.artists.extend((bar, label))
                    self.bars.append((name, bar))
                top = y - LANE_GAP
            ink, paper = qmc.palette['text'], qmc.palette['background']
            made = marks(qmc.timex, qmc.temp2, qmc.timeindex)
            left, right = ax.get_xlim()
            rows = flag_rows([(x - left) / (right - left) if right > left else 0.0 for _, x, _, _ in made])
            for (name, x, seconds, temp), row in zip(made, rows, strict=True):
                color = FLAG_COLORS.get(name, ink)
                line = ax.axvline(x, color=color, linewidth=1.4, alpha=0.85, zorder=LANE_ZORDER)
                flag = ax.text(x, top - row * FLAG_ROW, f'{name}\n{mmss(seconds)}' + (f' · {temp:.0f}°' if temp is not None else ''), transform=trans,
                    ha='center', va='top', fontsize='small', fontweight='bold', color=on_color(color), linespacing=1.15, zorder=FLAG_ZORDER,
                    clip_on=True, bbox={'boxstyle': 'round,pad=0.35,rounding_size=0.3', 'facecolor': color, 'edgecolor': paper, 'linewidth': 1.0})
                self.artists.extend((line, flag))
                self.flags.append(flag)
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)

    def draw_live(self) -> None:
        ax = self.qmc.ax
        if ax is None or self.open_bar is None or not self.qmc.timex:
            return
        bar, start, label = self.open_bar
        bar.set_width(max(0.0, self.qmc.timex[-1] - start))
        ax.draw_artist(bar)
        ax.draw_artist(label) # again, over the bar just drawn
