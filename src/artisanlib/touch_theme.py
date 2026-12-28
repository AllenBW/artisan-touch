#
# ABOUT
# The look of the roast screen: one set of colours, one typeface and one way to draw a button, used by the touch panel,
# the row over the graph, what the fork draws on the graph, and the fork's dialogs.
#
# The roast screen is read at arm's length and further, beside a hot machine, for a quarter of an hour at a time: warm
# near-black surfaces that recede, cream text, and colour only where it says something. A line's colour is its
# control's and its reading's colour too; amber is 'now'; red is heat, and what ends something.
#
# Everything is worked out from whether the window is dark or light (Theme.use), so the panel also fits Artisan's own
# themes. The graph and the window get their colours from the display preset (touch_controls.apply_display_preset),
# which is asked for once and can be undone with any theme of Config > Themes.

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

import os
import logging
from typing import Final, Any, TYPE_CHECKING

from PyQt6.QtGui import QColor, QFont, QFontDatabase

from artisanlib.util import getResourcePath

if TYPE_CHECKING:
    from PyQt6.QtWidgets import QLayout # pylint: disable=unused-import
    from artisanlib.main import ApplicationWindow # pylint: disable=unused-import

_log: Final[logging.Logger] = logging.getLogger(__name__)

SANS: Final[str] = 'Barlow Touch'
CONDENSED: Final[str] = 'Barlow Touch Condensed' # numbers and names: larger in the same width
FONT_FILES: Final[tuple[str, ...]] = ('BarlowTouch-Regular.ttf', 'BarlowTouch-Bold.ttf', 'BarlowTouchCondensed-Regular.ttf',
    'BarlowTouchCondensed-Bold.ttf')
RADIUS: Final[int] = 10 # of what can be pressed
CARD_RADIUS: Final[int] = 14 # of what only holds things

# The window and the graph, for the display preset: Artisan's palette entries by name, (dark, light)
GRAPH_PALETTE: Final[dict[str, tuple[str, str]]] = {
    'canvas': ('#14110f', '#f4efe8'), 'background': ('#1a1613', '#fffcf7'),
    'grid': ('#8f8171', '#b9ac9c'), 'title': ('#f4ece2', '#241c15'), 'text': ('#f4ece2', '#241c15'),
    'ylabel': ('#b3a698', '#6a5d50'), 'xlabel': ('#b3a698', '#6a5d50'),
    'rect1': ('#4f9d69', '#4f9d69'), 'rect2': ('#e3b341', '#e3b341'), 'rect3': ('#b0522a', '#b0522a'), 'rect4': ('#2f6fa8', '#2f6fa8'), # the phases
    'rect5': ('#4a4038', '#d9cfc2'), # the bands behind the fan and drum steps
    'legendbg': ('#221d19', '#fffcf7'), 'legendborder': ('#3a322b', '#d9cfc2'), 'statsanalysisbkgnd': ('#221d19', '#fffcf7'),
    'messages': ('#d8ccbe', '#4a3f35'), 'aucguide': ('#a9c8f5', '#2c62b0'), 'aucarea': ('#8f8171', '#9a8c7c'),
    'mettext': ('#1b1206', '#ffffff'), 'metbox': ('#f2a33c', '#955200'),
    'specialeventbox': ('#3a322b', '#e9e0d4'), 'specialeventtext': ('#f4ece2', '#241c15'),
    'bgeventmarker': ('#8f8171', '#9a8c7c'), 'bgeventtext': ('#d8ccbe', '#4a3f35'),
    'markers': ('#f4ece2', '#241c15'), 'watermarks': ('#f2a33c', '#c9782a'), 'timeguide': ('#8f8171', '#9a8c7c'),
}


class Theme:
    """The colours by what they are for. One instance (T), changed in place: what was styled with it is styled again."""

    def __init__(self) -> None:
        self.active = False # the touch panel is there: Artisan's buttons in the top row are drawn like the panel's
        self.dark = True
        self.top_size:tuple[int, int, int]|None = None # width, height and text of ON, OFF and START; None: as Artisan has them
        self.use(True)

    def use(self, dark:bool) -> None:
        self.dark = dark
        tint = '255,236,214' if dark else '60,40,20' # the surfaces are this over the window's own colour
        self.ink = '#f4ece2' if dark else '#241c15' # what is read
        self.muted = '#b3a698' if dark else '#6a5d50' # what names it
        self.faint = '#93867a' if dark else '#84776a' # what can't be pressed now
        self.surface = f'rgba({tint},0.050)' if dark else f'rgba({tint},0.045)' # a card
        self.line = f'rgba({tint},0.13)' if dark else f'rgba({tint},0.16)' # a card's edge
        self.top, self.bottom = (f'rgba({tint},0.175)', f'rgba({tint},0.105)') if dark else ('rgba(255,255,255,0.95)', 'rgba(255,255,255,0.60)')
        self.edge, self.edge_top, self.edge_bottom = (f'rgba({tint},0.20)', f'rgba({tint},0.36)', 'rgba(0,0,0,0.55)') if dark else (
            f'rgba({tint},0.24)', f'rgba({tint},0.16)', f'rgba({tint},0.42)')
        self.pressed = f'rgba({tint},0.32)' if dark else f'rgba({tint},0.18)'
        self.off = f'rgba({tint},0.045)' if dark else f'rgba({tint},0.05)' # a button that takes no tap now
        self.attention = '#f2a33c' if dark else '#955200' # now, or missing
        self.attention_fill = '#f2a33c' # the same as a surface, with dark text on it either way
        self.on_attention = '#1b1206'
        self.accent = '#a9c8f5' if dark else '#2c62b0' # the guide, and what it says comes next
        self.good = '#7fd092' if dark else '#24743a'
        self.bad = '#ff8674' if dark else '#b3261e'
        self.heat = '#c4452a' # an element that is on
        self.stop = '#c93a2b' # ends the recording
        self.field = 'rgba(0,0,0,0.28)' if dark else 'rgba(255,255,255,0.85)'
        self.window = GRAPH_PALETTE['canvas'][0 if dark else 1]


T: Final[Theme] = Theme()

# the stages of a roast, on the graph and on the buttons that end them (DRY END starts the Maillard stage, and so on)
STAGE_COLORS: Final[dict[str, str]] = {'DRYING': '#4f9d69', 'MAILLARD': '#e3b341', 'DEVELOPMENT': '#b0522a'}


def is_dark(color:Any) -> bool:
    c = QColor(str(color)[:7])
    return c.isValid() and c.lightnessF() < 0.5


def register_fonts() -> None:
    for name in FONT_FILES:
        try:
            if QFontDatabase.addApplicationFont(os.path.join(getResourcePath(), name)) < 0:
                _log.warning('font not loaded: %s', name) # the system's own font is used instead
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)


def font(px:float, bold:bool = False, condensed:bool = False) -> QFont:
    f = QFont(CONDENSED if condensed else SANS)
    f.setPixelSize(max(1, int(round(px))))
    f.setBold(bold)
    return f


# the graph's text in the panel's typeface, with the fonts it had before for the characters this one has not
def use_graph_font(aw:'ApplicationWindow') -> None:
    try:
        import matplotlib as mpl # pylint: disable=import-outside-toplevel
        from matplotlib.font_manager import fontManager, FontProperties # pylint: disable=import-outside-toplevel
        known = {f.name for f in fontManager.ttflist}
        for name, family in zip(FONT_FILES, (SANS, SANS, CONDENSED, CONDENSED), strict=True):
            if family not in known:
                fontManager.addfont(os.path.join(getResourcePath(), name))
        families = [f for f in mpl.rcParams['font.family'] if f != SANS]
        mpl.rcParams['font.family'] = [SANS, *families]
        if not any(f in {'DejaVu Sans', 'sans-serif'} for f in families):
            mpl.rcParams['font.family'].append('DejaVu Sans')
        aw.mpl_fontproperties = FontProperties() # what Artisan writes on the graph with
    except Exception as e: # pylint: disable=broad-except
        _log.exception(e)


# text on a coloured surface: the one of cream and near-black that reads better on it
def on_color(color:str) -> str:
    def luminance(c:QColor) -> float:
        def linear(v:float) -> float:
            return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
        return 0.2126 * linear(c.redF()) + 0.7152 * linear(c.greenF()) + 0.0722 * linear(c.blueF())
    def contrast(a:float, b:float) -> float:
        return (max(a, b) + 0.05) / (min(a, b) + 0.05)
    here = luminance(QColor(color))
    light, dark = '#fdf6ee', '#1b1206'
    return light if contrast(here, luminance(QColor(light))) >= contrast(here, luminance(QColor(dark))) else dark


# What can be pressed looks raised: a light edge above, a dark one below, lighter at the top than at the bottom, and
# sunk while pressed. What only shows a value (the guide, a reading, a set value) is flat and has no edge. The edges
# are one pixel in every state: no button changes its size
def raised(selector:str = 'QPushButton') -> str:
    return (f' {selector} {{ color: {T.ink}; border: 1px solid {T.edge}; border-top-color: {T.edge_top}; border-bottom-color: {T.edge_bottom};'
        f' background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {T.top}, stop:1 {T.bottom}); border-radius: {RADIUS}px; }}'
        f' {selector}:pressed {{ background: {T.pressed}; border-top-color: {T.edge_bottom}; border-bottom-color: {T.edge}; }}')


# a raised button that is a colour: the mark button, an element that is on, the preset in use
def filled(selector:str, color:str) -> str:
    c = QColor(color)
    return (f' {selector} {{ color: {on_color(color)}; border: 1px solid {c.lighter(125).name()}; border-top-color: {c.lighter(150).name()};'
        f' border-bottom-color: {c.darker(170).name()};'
        f' background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {c.lighter(110).name()}, stop:1 {c.darker(106).name()}); }}'
        f' {selector}:pressed {{ background: {c.darker(135).name()}; }}')


# a button that takes no tap now: there, in its place, and quiet
def resting(selector:str) -> str:
    return f' {selector} {{ color: {T.faint}; background: {T.off}; border: 1px solid {T.line}; }}'


# ON, OFF, START and RESET in the top row (styles.push_button_style asks for this while the panel is there): what
# starts something is cream, what ends it is red, so the red button is only there when there is something to end
def top_button(button:str, min_height:int, min_width:int, font_size:int) -> str:
    if T.top_size is not None: # as tall as a finger needs
        min_width, min_height, font_size = T.top_size
    color = {'ON': T.stop, 'PIDactive': T.stop, 'OFF': T.ink, 'STOP': T.ink}.get(button)
    size = (f' QPushButton {{ min-height: {min_height}px; min-width: {min_width}px; padding-left: 8px; padding-right: 8px;'
        f" border-radius: {RADIUS}px; font-family: '{SANS}'; font-weight: bold; font-size: {font_size}px; }}")
    return raised() + (filled('QPushButton', color) if color is not None else '') + size + resting('QPushButton:!enabled')


# room around and between what a dialog holds
def dialog_room(layout:'QLayout', mm:float) -> None:
    edge = int(round(3.5 * mm))
    layout.setContentsMargins(edge, edge, edge, edge)
    layout.setSpacing(int(round(1.3 * mm)))


# the fork's dialogs: what is typed or listed is sunk, what is pressed is raised, a button that is chosen
# is cream, the one that finishes the dialog amber
def dialog_style(h:int) -> str:
    chosen = filled('QPushButton:checked', T.ink) + ''.join(filled(f'QPushButton#{name}', T.attention_fill)
        for name in ('setup_apply', 'weigh_apply', 'tasting_save', 'agent_send'))
    return (f" QDialog, QMainWindow {{ background: {T.window}; }} QDialog QWidget {{ font-family: '{SANS}'; }}"
        f' QLabel {{ color: {T.muted}; background: transparent; font-size: {int(h * 0.32)}px; }}'
        f' QLabel#setup_plan, QLabel#plan_text, QLabel#weigh_result, QLabel#tasting_last, QLabel#tasting_earlier {{ color: {T.ink}; }}'
        f' QLabel#plan_text {{ font-size: {int(h * 0.38)}px; }}'
        + raised() + f' QPushButton {{ min-height: {h}px; min-width: {int(h * 1.2)}px; padding: 0px {int(h * 0.22)}px; font-size: {int(h * 0.36)}px; }}'
        + chosen + resting('QPushButton:disabled') +
        # what scrolls inside a dialog, and the list of a box, have the window's own palette otherwise (light on a light desktop)
        f' QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}'
        f' QScrollBar:vertical {{ background: transparent; border: none; width: {int(h * 0.28)}px; margin: 0px; }}'
        f' QScrollBar::handle:vertical {{ background: {T.faint}; border: none; border-radius: {int(h * 0.09)}px; min-height: {h}px; margin: 0px {int(h * 0.05)}px; }}'
        ' QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }'
        ' QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: none; }'
        f' QComboBox QAbstractItemView {{ color: {T.ink}; background: {T.window}; border: 1px solid {T.line}; selection-background-color: {T.ink};'
        f' selection-color: {on_color(T.ink)}; }}'
        f' QLineEdit, QComboBox, QTextEdit, QPlainTextEdit, QListWidget, QTextBrowser {{ color: {T.ink}; background: {T.field}; border: 1px solid {T.line};'
        f' border-radius: {RADIUS}px; padding: 2px 10px; selection-background-color: {T.accent}; selection-color: {on_color(T.accent)}; }}'
        f' QLineEdit:focus, QComboBox:focus {{ border: 1px solid {T.attention}; }}'
        f' QLineEdit, QComboBox {{ min-height: {h}px; font-size: {int(h * 0.42)}px; }}'
        f' QComboBox QLineEdit {{ border: none; background: transparent; padding: 0px; }}'
        f' QListWidget {{ font-size: {int(h * 0.33)}px; padding: 4px; }}'
        f' QListWidget::item {{ min-height: {h}px; padding-left: 8px; border-radius: {RADIUS - 3}px; }}'
        f' QListWidget::item:selected {{ background: {T.pressed}; color: {T.ink}; }}')
