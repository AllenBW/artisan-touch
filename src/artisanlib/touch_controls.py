#
# ABOUT
# Touch control panel for the event sliders actually used while roasting (by default fan and drum):
# large -/+ buttons in fixed steps, one-tap presets, run/stop, and the actual drive speed next to the setpoint.
# Every change goes through the slider path (moveslider + sliderReleased), so the MODBUS command, the event
# record and the slider/LCD updates are exactly those of moving the slider by hand. MODBUS writes are shown as
# sending until the device confirms them, and as not confirmed if it does not.
#
# Also keeps the bottom of the window clear of an auto-hidden taskbar and offers a roast screen display preset.
#
# Also places the heating element buttons, the next roast mark (one large button instead of Artisan's row of mark
# buttons under the graph) and the readings (Artisan's LCD column, enlarged) in the panel, and the legend in the top row.
#
# Configuration (QSettings group 'TouchControls'): enabled, step, bottomSafeMargin, presetVersion, layoutVersion, leftHanded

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

import re
import sys
import time
import logging
from typing import override, Final, Any, TYPE_CHECKING

from PyQt6.QtCore import Qt, QObject, QEvent, QTimer, QSettings, QRectF, QPointF, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QFontMetrics, QPainter, QPen, QPaintEvent, QPolygonF
from PyQt6.QtWidgets import (QApplication, QWidget, QFrame, QLabel, QPushButton, QVBoxLayout, QHBoxLayout, QGridLayout,
    QBoxLayout, QSizePolicy, QMessageBox, QScrollArea, QToolButton)

from artisanlib.axis_labels import AxisLabels
from artisanlib.element_lanes import BACKGROUND_COLOR
from artisanlib.hold_button import HoldButton
from artisanlib.roast_assist import BUTTON_MM, RoastAssist
from artisanlib.touch_theme import (T, SANS, CONDENSED, CARD_RADIUS, GRAPH_PALETTE, filled, font as theme_font, is_dark, raised,
    register_fonts, use_graph_font)
from artisanlib.graph_look import GraphLook, own_colors
from artisanlib.styles import push_button_style

if TYPE_CHECKING:
    from artisanlib.main import ApplicationWindow # pylint: disable=unused-import

_log: Final[logging.Logger] = logging.getLogger(__name__)

# event type (slider) index -> section; presets are slider values, from the 154 logged roasts of this machine;
# 'on'/'off' name the custom event buttons whose actions start and stop the drive; 'label_scale' turns the value sent
# into the slider's unit for the logged event label (the drives take 0.1 Hz steps, confirmed on the drive's keypad:
# slider 30 sends 300 and the drive shows 30.0 Hz)
DEFAULT_SECTIONS: Final[list[dict[str, Any]]] = [
    {'slider': 0, 'name': 'Fan', 'presets': [20, 30, 50, 60, 80, 120], 'on': 'Fan On', 'off': 'Fan Off', 'label_scale': 0.1},
    {'slider': 1, 'name': 'Drum', 'presets': [20, 25, 30, 50], 'on': 'Drum On', 'off': 'Drum Off', 'label_scale': 0.1},
]
DEFAULT_STEP: Final[int] = 5
COMMIT_DELAY_MS: Final[int] = 700 # -/+ taps within this time are combined into one command and one event
CONFIRM_TIMEOUT_MS: Final[int] = 3000 # a write not confirmed within this time is shown as not confirmed
TASKBAR_PX: Final[int] = 48 # height of the Windows 11 taskbar that an auto-hidden taskbar shows over the window
# bump to offer the display preset again on existing profiles. 2: line colours that can be told apart, a dashed
# background roast, Artisan's own legend off (the legend row names the lines)
# 3: the window and the graph in the panel's own colours (touch_theme.GRAPH_PALETTE), the lines brighter on them
PRESET_VERSION: Final[int] = 3
# The lines' colours of the display preset, by what the line is: (on a dark graph, on a light graph). Six colours that
# can be told apart pairwise, also with a red or green colour vision deficiency: each set was searched for and passes,
# for all 15 pairs, a colour difference of at least 8 (OKLab x 100) under simulated protanopia and deuteranopia and of
# at least 15 with full colour vision, a lightness within the band for its surface and a contrast of 3:1 against it.
# The dark set was searched for again on the preset's own graph background (contrast 5:1 and more there).
# Before, on the FZ94 profile, BT, the background's BT, the exhaust temperature and the fan's steps were four reds,
# and the rate of rise, the background's rate of rise and the drum's steps three blues
LINE_COLORS: Final[dict[str, tuple[str, str]]] = {
    'bt': ('#ff6f43', '#923002'), # ember: the beans
    'et': ('#55ad6c', '#49a478'), # green: the air
    'deltabt': ('#f5cc63', '#ee560c'), # the rate of rise
    'extra': ('#ca8cdc', '#b16cd9'), # the first extra curve (the exhaust temperature on the FZ94)
    'fan': ('#4487fa', '#0b3ed2'),
    'drum': ('#62d8cd', '#8a0c8b'),
}
# bump to apply new layout defaults (apply_layout_defaults) on existing profiles, each once. 1: sliders hidden, as the
# panel's presets and -/+ set fan and drum, and the readings in the row under the top row. 2: the background roast's
# fan/drum event lines off (its curves and marks stay)
LAYOUT_VERSION: Final[int] = 4
MODBUS_WRITE: Final = re.compile(r'write\w*\(\s*\[\s*(\d+)\s*,\s*(\d+)') # slave and register of a MODBUS write command

_instance: 'TouchControls|None' = None
extra_menu_actions: list[QAction] = [] # View menu actions of other fork modules, added again when the menu is rebuilt


def add_menu_action(aw:'ApplicationWindow', action:QAction) -> None:
    extra_menu_actions.append(action)
    if aw.viewMenu is not None and action not in aw.viewMenu.actions():
        aw.viewMenu.addAction(action)


def px_per_mm(widget:QWidget) -> float:
    screen = widget.screen() or QApplication.primaryScreen()
    if screen is not None and screen.physicalSize().width() > 0:
        return screen.geometry().width() / screen.physicalSize().width()
    return 96 / 25.4


# the screen edge the Windows taskbar is on ('bottom', 'top', 'left', 'right'), None if unknown
def taskbar_edge() -> str|None:
    if sys.platform == 'win32': # as a block, so type checkers on other platforms skip it rather than flag it unreachable
        try:
            import ctypes
            from ctypes import wintypes
            class APPBARDATA(ctypes.Structure): # pylint: disable=too-few-public-methods
                _fields_ = [('cbSize', wintypes.DWORD), ('hWnd', wintypes.HWND), ('uCallbackMessage', wintypes.UINT),
                    ('uEdge', wintypes.UINT), ('rc', wintypes.RECT), ('lParam', wintypes.LPARAM)]
            data = APPBARDATA(cbSize=ctypes.sizeof(APPBARDATA))
            if ctypes.windll.shell32.SHAppBarMessage(5, ctypes.byref(data)): # ABM_GETTASKBARPOS
                return {0: 'left', 1: 'top', 2: 'right', 3: 'bottom'}.get(data.uEdge)
        except Exception as e: # pylint: disable=broad-except
            _log.debug(e)
    return None


OFF_CONFIRM_S: Final[float] = 4.0 # how long the second tap on OFF has
OFF_START_SAMPLES: Final[int] = 2 # OFF takes no tap until this many readings are recorded after START


class OffGuard(QObject):
    """Keeps a recording from being ended by a slip. OFF takes the place of START when a recording starts, so the second
    tap of a double tap on START landed on OFF: for the first readings after START, OFF takes no tap. And between
    CHARGE and DROP (beans in the drum) the first tap on OFF only asks: the recording ends with a second tap within
    OFF_CONFIRM_S. A recording that was ended cannot be taken up again."""

    def __init__(self, aw:'ApplicationWindow') -> None:
        super().__init__(aw)
        self.aw = aw
        self.confirm_until = 0.0
        self.said = ''
        self.blocked = 0 # taps not let through (for the tests)
        aw.buttonONOFF.installEventFilter(self)

    def restore(self) -> None:
        button = self.aw.buttonONOFF
        if self.said and button.text() == 'OFF?\nagain':
            button.setText(self.said)
        self.said = ''

    @override
    def eventFilter(self, a0:'QObject|None', a1:'QEvent|None') -> bool: # pylint: disable=invalid-name,unused-argument
        if a1 is None or a1.type() not in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease, QEvent.Type.MouseButtonDblClick):
            return False
        try:
            qmc = self.aw.qmc
            if not qmc.flagstart:
                return False
            released = a1.type() == QEvent.Type.MouseButtonRelease
            if len(qmc.timex) < OFF_START_SAMPLES: # the second tap of a double tap on START
                self.blocked += int(released)
                return True
            now = time.monotonic()
            if qmc.timeindex[0] > -1 and qmc.timeindex[6] <= 0 and now > self.confirm_until:
                if released:
                    self.blocked += 1
                    self.confirm_until = now + OFF_CONFIRM_S
                    button = self.aw.buttonONOFF
                    self.said = button.text()
                    button.setText('OFF?\nagain')
                    QTimer.singleShot(int(OFF_CONFIRM_S * 1000), self.restore)
                    self.aw.sendmessage('Beans are in the drum (no DROP yet): tap OFF again to end the recording')
                return True
            if released:
                self.confirm_until = 0.0
                self.restore()
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
        return False


class SliderSection(QFrame):
    """Controls for one event slider: setpoint and actual value, -/+ step buttons, presets, run/stop."""

    def __init__(self, aw:'ApplicationWindow', config:dict[str, Any], step:int, mm:float) -> None:
        super().__init__()
        self.aw = aw
        self.n:int = int(config['slider'])
        self.name:str = str(config['name'])
        self.step = step
        self.labels:dict[str, str] = {state: str(config[state]) for state in ('on', 'off') if config.get(state)}
        self.pending:int|None = None # target shown while -/+ taps are being collected
        self.touched = 0.0 # when the operator last tapped a button of this section (time.monotonic())
        self.cue:tuple[int|None, str, bool] = (None, '', False) # the value a cue says to set, how it is said, whether it is due
        self.sending:bool = False # a write was sent and is not yet confirmed
        self.problem:str = '' # last write that was not confirmed
        # the value this panel last sent, while the roaster is on. The slider value itself follows the drive's readback
        # (the fan and drum quantifiers move it while the drive ramps), so it is no base for -/+ and no reason to skip
        # a tap: tapping 90 while a ramp to 120 passed 90 must still send 90
        self.last_sent:int|None = None
        self.last_flagon = bool(aw.qmc.flagon)
        slider = getattr(aw, f'slider{self.n + 1}', None)
        if slider is not None: # moved by hand: from then on the slider's value is the setpoint again
            slider.sliderReleased.connect(self.forget_sent)
        self.commit_timer = QTimer(self)
        self.commit_timer.setSingleShot(True)
        self.commit_timer.timeout.connect(self.commit)
        self.confirm_timer = QTimer(self)
        self.confirm_timer.setSingleShot(True)
        self.confirm_timer.timeout.connect(lambda: self.confirmed(False, 'no confirmation'))
        key = self.name.lower()
        self.setObjectName(f'touch_{key}')

        button_h = int(round(BUTTON_MM * mm)) # tall for reliable finger taps: the panel has the room
        self.button_h = button_h
        self.style_color = ''
        self.apply_style()

        self.title = QLabel(self.name.upper())
        self.title.setObjectName(f'touch_{key}_title')
        self.value = QLabel('--')
        self.value.setObjectName(f'touch_{key}_value')
        self.value.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.actual = QLabel('')
        self.actual.setObjectName(f'touch_{key}_actual')
        self.actual.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # always one line high, also while empty: a line appearing or going would move the presets under it
        self.actual.setFixedHeight(int(round(button_h * 0.32 * 1.3)))
        self.actual.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

        minus = QPushButton(f'−{step}')
        minus.setObjectName(f'touch_{key}_minus')
        minus.clicked.connect(lambda: self.nudge(-self.step))
        plus = QPushButton(f'+{step}')
        plus.setObjectName(f'touch_{key}_plus')
        plus.clicked.connect(lambda: self.nudge(self.step))
        for b in (minus, plus):
            b.setMinimumWidth(int(round(15 * mm))) # the value between them needs the room for three digits
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        value_row = QHBoxLayout()
        value_row.addWidget(minus)
        value_row.addWidget(self.value, 1)
        value_row.addWidget(plus)

        presets = QGridLayout()
        presets.setSpacing(int(round(1.5 * mm)))
        self.preset_buttons:dict[int, QPushButton] = {}
        values = list(config.get('presets', []))
        # one row of up to four, else two rows of equal length (six: three and three), so that the buttons fill the
        # section's width with no empty place in the grid
        per_row = len(values) if len(values) <= 4 else (len(values) + 1) // 2
        for i, v in enumerate(values):
            b = QPushButton(str(v))
            b.setObjectName(f'touch_{key}_preset_{v}')
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _=False, value=v: self.tapped(value))
            presets.addWidget(b, i // per_row, i % per_row)
            self.preset_buttons[int(v)] = b

        # Run / Stop share the title row, to keep the panel short enough for the screen
        title_row = QHBoxLayout()
        title_row.addWidget(self.title, 1)
        self.run_buttons:dict[str, QPushButton] = {}
        for state in self.labels:
            run_button:QPushButton
            if state == 'off':
                # a fan or a drum stopped with beans in the drum and the elements on is how a roast is lost: while a
                # roast is on, Stop needs the finger to stay on it (+5 is 3 mm under it). Otherwise it is a tap
                stop = HoldButton('Stop')
                stop.needs_hold = self.roasting
                stop.acted.connect(lambda s=state: self.run(s))
                stop.let_go.connect(lambda: self.aw.sendmessage(f'Hold Stop to stop the {self.name.lower()} during a roast'))
                run_button = stop
            else:
                run_button = QPushButton('Run')
                run_button.clicked.connect(lambda _=False, s=state: self.run(s))
            run_button.setObjectName(f'touch_{key}_{state}')
            run_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            run_button.setMinimumWidth(int(round(16 * mm)))
            title_row.addWidget(run_button)
            self.run_buttons[state] = run_button

        self.title.setContentsMargins(int(round(1.0 * mm)), 0, 0, 0)
        layout = QVBoxLayout(self)
        layout.setSpacing(int(round(1.0 * mm)))
        layout.setContentsMargins(*([int(round(1.5 * mm))] * 4))
        layout.addLayout(title_row)
        layout.addLayout(value_row, 1) # what height the column has left is air around the value
        layout.addWidget(self.actual)
        layout.addLayout(presets)

    # the section in the colour of its line on the graph (again after the display preset changed that colour). The
    # buttons are raised; the value set and the value read back are flat text
    def apply_style(self) -> None:
        color = self.event_color()
        if color == self.style_color:
            return
        self.style_color = color
        self.restyle()

    # the look, in the colours of artisanlib/touch_theme.py: a card with the control's name and the preset in use in the
    # colour of its line. Stop is the one button of the panel with red text: it is looked for in a hurry
    def restyle(self) -> None:
        color, key, h = self.style_color, self.name.lower(), self.button_h
        self.setStyleSheet(f"""
            QFrame#touch_{key} {{ background: {T.surface}; border: 1px solid {T.line}; border-radius: {CARD_RADIUS}px; }}
            QFrame#touch_{key}[problem="true"] {{ border: 2px solid {T.bad}; }}
            QLabel {{ background: transparent; font-family: '{CONDENSED}'; }}
            QLabel#touch_{key}_title {{ font-size: {int(h * 0.52)}px; font-weight: bold; color: {color}; }}
            QLabel#touch_{key}_value {{ font-size: {int(h * 0.86)}px; font-weight: bold; color: {T.ink}; }}
            QLabel#touch_{key}_actual {{ font-size: {int(h * 0.34)}px; color: {T.muted}; }}
            QLabel#touch_{key}_actual[problem="true"] {{ color: {T.bad}; font-weight: bold; }}
            """ + raised() + filled('QPushButton[active="true"]', color) + f"""
            QPushButton {{ min-height: {h}px; font-family: '{CONDENSED}'; font-weight: bold; font-size: {int(h * 0.44)}px; }}
            QPushButton:disabled {{ color: {T.faint}; background: {T.off}; }}
            QPushButton[cue="next"] {{ border: 2px dashed {T.accent}; min-height: {h - 2}px; }}
            QPushButton[cue="now"] {{ border: 4px solid {T.attention}; min-height: {h - 6}px; }}
            QLabel#touch_{key}_actual[cue="next"] {{ color: {T.accent}; }}
            QLabel#touch_{key}_actual[cue="now"] {{ color: {T.attention}; font-weight: bold; }}
            QPushButton#touch_{key}_on {{ color: {T.good}; font-size: {int(h * 0.38)}px; }}
            QPushButton#touch_{key}_off {{ color: {T.bad}; font-size: {int(h * 0.38)}px; }}
            QPushButton#touch_{key}_off[hold="true"] {{ font-size: {int(h * 0.31)}px; }}
            """)

    def event_color(self) -> str:
        try:
            return str(self.aw.qmc.EvalueColor[self.n])
        except Exception: # pylint: disable=broad-except
            return '#2b7bb9'

    # slave and register the slider's MODBUS command writes to, None if it is not a MODBUS write
    def target(self) -> tuple[int, int]|None:
        try:
            if self.aw.eventslideractions[self.n] == 2: # MODBUS command
                m = MODBUS_WRITE.search(self.aw.eventslidercommands[self.n])
                if m:
                    return int(m.group(1)), int(m.group(2))
        except Exception: # pylint: disable=broad-except
            pass
        return None

    def limits(self) -> tuple[int, int]:
        return int(self.aw.eventslidermin[self.n]), int(self.aw.eventslidermax[self.n])

    def current(self) -> int:
        return int(self.aw.eventslidervalues[self.n])

    # the setpoint as this panel knows it: what it last sent, else the slider's value
    def setpoint(self) -> int:
        return self.last_sent if self.last_sent is not None else self.current()

    def forget_sent(self) -> None:
        self.last_sent = None

    def clamp(self, v:int) -> int:
        lo, hi = self.limits()
        return max(lo, min(hi, v))

    # -/+ : show the new target at once, send it when the taps stop
    # a preset tapped by the operator (the app sets a value with set_now: AUTO, the charge preset)
    def tapped(self, v:int) -> None:
        self.touched = time.monotonic()
        self.set_now(v)

    # what a cue says to set this control to: the preset with that value is outlined (dashed while it is coming, solid
    # when it is due), and the line under the value says it while that line has nothing else to say
    def set_cue(self, value:int|None, text:str, due:bool) -> None:
        self.cue = (value, text, due)

    def nudge(self, delta:int) -> None:
        self.touched = time.monotonic()
        base = self.pending if self.pending is not None else self.setpoint()
        self.pending = self.clamp(int(round((base + delta) / self.step)) * self.step)
        self.refresh()
        self.commit_timer.start(COMMIT_DELAY_MS)

    # presets are sent immediately, always: the write is idempotent, and a skipped tap could leave a ramp running
    def set_now(self, v:int) -> None:
        self.commit_timer.stop()
        self.pending = self.clamp(v)
        self.commit(always=True)

    def commit(self, always:bool = False) -> None:
        if self.pending is None:
            return
        v, self.pending = self.pending, None
        if not always and v == self.setpoint() and not self.problem:
            self.refresh() # -/+ back to the value already sent and confirmed: no second command, no second event
            return
        try:
            self.aw.moveslider(self.n, v)
            self.aw.sliderReleased(self.n, force=True, updateLCD=True) # sends the slider's command and records the event
            self.last_sent = v
            if self.target() is not None:
                self.sending = True
                self.confirm_timer.start(CONFIRM_TIMEOUT_MS)
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
        self.refresh()

    # outcome of a MODBUS write to this section's device (called on the GUI thread)
    def on_write(self, slave:int, register:int, confirmed_ok:bool) -> None:
        target = self.target()
        if target is None or slave != target[0]:
            return
        if register == target[1]: # the speed (also when set with the slider)
            self.confirmed(confirmed_ok, 'not confirmed')
        else: # run/stop or another command to the same drive
            run_problem = f'{self.name} run/stop not confirmed'
            if not confirmed_ok:
                self.problem = run_problem
            elif self.problem == run_problem:
                self.problem = ''
            self.refresh()

    def confirmed(self, ok:bool, problem:str) -> None:
        self.sending = False
        self.confirm_timer.stop()
        self.problem = '' if ok else f'{self.name} {self.current()} {problem}'
        self.refresh()

    def extra_button(self, label:str) -> QPushButton|None:
        for b in self.aw.buttonlist:
            if b.text().replace('\n', ' ').strip() == label:
                return b
        return None

    # beans are in the drum: between CHARGE and DROP of a roast that is being recorded
    def roasting(self) -> bool:
        qmc = self.aw.qmc
        return bool(qmc.flagstart) and qmc.timeindex[0] > -1 and qmc.timeindex[6] <= 0

    def run(self, state:str) -> None:
        self.touched = time.monotonic()
        b = self.extra_button(self.labels[state])
        if b is not None:
            b.click() # runs the custom button's own action

    def actual_value(self) -> float|None:
        try:
            if self.aw.eventquantifieractive[self.n]:
                temp, _ = self.aw.quantifier2tempandtime(self.n)
                if temp is not None and len(temp) > 0 and temp[-1] not in (None, -1):
                    return float(temp[-1])
        except Exception: # pylint: disable=broad-except
            pass
        return None

    @staticmethod
    def set_property(w:QWidget, name:str, value:str) -> None:
        if w.property(name) != value:
            w.setProperty(name, value)
            style = w.style()
            if style is not None:
                style.unpolish(w)
                style.polish(w)

    def refresh(self) -> None:
        if bool(self.aw.qmc.flagon) != self.last_flagon: # a new session starts from the slider's value
            self.last_flagon = bool(self.aw.qmc.flagon)
            self.last_sent = None
        shown = self.pending if self.pending is not None else self.setpoint()
        self.value.setText(f'{shown}' + (' …' if self.pending is not None else ''))
        stop = self.run_buttons.get('off')
        if stop is not None: # says that it has to be held, while it has to
            label = 'Stop\n(hold)' if self.roasting() else 'Stop'
            if stop.text() != label:
                stop.setText(label)
            self.set_property(stop, 'hold', 'true' if self.roasting() else 'false')
        if self.problem:
            text = self.problem
        elif self.sending:
            text = 'sending…'
        else:
            # the value read back, while it is not the value set (the drive ramps, or does not follow): shown under
            # the same number it said the same thing twice
            actual = self.actual_value()
            text = f'actual {actual:.1f}' if actual is not None and self.aw.qmc.flagon and abs(actual - shown) >= 1 else ''
        cue_value, cue_text, cue_due = self.cue
        cue = ('now' if cue_due else 'next') if cue_value is not None else ''
        said = '' # the line says the cue only when it has nothing of its own to say
        if cue and not text:
            text, said = cue_text, cue
        self.set_property(self.actual, 'cue', said)
        for v, b in self.preset_buttons.items():
            self.set_property(b, 'cue', cue if v == cue_value else '')
        self.actual.setText(text)
        self.apply_style()
        self.set_property(self.actual, 'problem', 'true' if self.problem else 'false')
        self.set_property(self, 'problem', 'true' if self.problem else 'false')
        for v, b in self.preset_buttons.items():
            self.set_property(b, 'active', 'true' if v == shown else 'false')
        for state, b in self.run_buttons.items(): # a missing custom button disables run/stop instead of failing silently
            found = self.extra_button(self.labels[state]) is not None
            b.setEnabled(found)
            b.setToolTip('' if found else QApplication.translate('Message', 'No custom button "{0}"').format(self.labels[state]))


class WriteRelay(QObject): # pyright: ignore[reportGeneralTypeIssues]
    """Carries MODBUS write outcomes from the MODBUS thread to the GUI thread."""
    written = pyqtSignal(int, int, int, bool)


class TouchControls(QObject): # pyright: ignore[reportGeneralTypeIssues]
    def __init__(self, aw:'ApplicationWindow') -> None:
        super().__init__()
        self.aw = aw
        settings = QSettings()
        settings.beginGroup('TouchControls')
        self.enabled = bool(settings.value('enabled', True, type=bool))
        step = int(settings.value('step', DEFAULT_STEP, type=int))
        self.fixed_margin = int(settings.value('bottomSafeMargin', -1, type=int)) # -1: automatic
        preset_version = int(settings.value('presetVersion', 0, type=int))
        layout_version = int(settings.value('layoutVersion', 0, type=int))
        settings.endGroup()

        mm = px_per_mm(aw)
        self.mm = mm
        register_fonts()
        T.use(is_dark(aw.qmc.palette.get('canvas', '')))
        T.active = self.enabled
        if T.active and aw.qmc.graphfont == 0: # later: aw.setFonts()
            use_graph_font(aw)
        self.readings_sized:tuple[int, int] = (0, 0) # the width and height the readings were last given
        # the panel scrolls when the screen is too short for it: its rows are never squeezed into each other
        self.panel = QScrollArea()
        self.panel.setObjectName('touchPanel')
        self.panel.setWidgetResizable(True)
        self.panel.setFrameShape(QFrame.Shape.NoFrame)
        self.panel.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QFrame()
        content.setObjectName('touchPanelContent')
        self.panel.setWidget(content)
        self.panel.setStyleSheet(f"QScrollArea#touchPanel, QFrame#touchPanelContent {{ background: transparent; }} QWidget {{ font-family: '{SANS}'; }}")
        viewport = self.panel.viewport()
        if viewport is not None:
            viewport.setAutoFillBackground(False)
        # Two columns, and every button of the roast in them (the element buttons and the mark button were in the row
        # under the top row, at the other end of the screen from the fan and the drum): on the left what the roast is
        # doing and what to do next (the guide, what comes after, the mark button, the elements, the tiles), on the
        # right the fan and the drum, with AUTO over them. The graph gives up the width of one column for it
        # Over the two columns, across the panel's whole width: the readings (ET, BT, the rate of rise, the extra
        # channels), larger than Artisan has them. They were in a row of their own under the top row, which took its
        # height from the graph over the whole width of the window
        outer = QVBoxLayout(content)
        outer.setContentsMargins(int(mm), int(mm), int(mm), int(mm))
        outer.setSpacing(int(round(2 * mm)))
        outer.addWidget(self.make_readings(mm))
        columns = QHBoxLayout()
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(int(round(2 * mm)))
        outer.addLayout(columns, 1)
        self.columns = columns
        self.sections = [SliderSection(aw, config, step, mm) for config in DEFAULT_SECTIONS
            if config['slider'] < len(aw.eventslidervisibilities) and aw.eventslidervisibilities[config['slider']]]
        by_name = {s.name.lower(): s for s in self.sections}
        fan, drum = by_name.get('fan'), by_name.get('drum')
        self.assist = RoastAssist(aw, mm, fan.set_now if fan is not None else None, drum.set_now if drum is not None else None,
            (lambda: fan.run('on')) if fan is not None else None, (lambda: drum.run('on')) if drum is not None else None,
            {name: s for name, s in by_name.items() if name in {'fan', 'drum'}})
        column_width = int(round(52 * mm))
        left, right = QVBoxLayout(), QVBoxLayout()
        for column in (left, right):
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(int(round(2 * mm)))
        left.addWidget(self.assist.guide, 1) # the guide takes the height the column has left: no empty room under it
        left.addWidget(self.assist.queue)
        second_row = QHBoxLayout()
        second_row.addWidget(self.assist.second_button, 2)
        second_row.addWidget(self.assist.undo_button, 1)
        left.addLayout(second_row)
        left.addWidget(self.assist.step_button)
        left.addWidget(self.assist.elements_bar)
        left.addWidget(self.assist.box)
        self.inner_width = 2 * column_width + columns.spacing() # what the readings over the columns have
        right.addWidget(self.assist.auto_button)
        for s in self.sections:
            right.addWidget(s, len(s.preset_buttons)) # the column is filled to the bottom, as the left one is
        if not self.sections:
            right.addStretch(1)
        for column in (left, right):
            holder = QFrame()
            holder.setFixedWidth(column_width)
            holder.setObjectName('touchColumn')
            holder.setLayout(column)
            columns.addWidget(holder)
        self.content = content
        self.min_width = 2 * column_width + int(round(2 * mm)) + 2 * int(mm)
        self.fit_width()
        # the roast's time is read from across the room: Artisan's timer, larger
        aw.lcd1.setMinimumHeight(int(round(11 * mm)))
        aw.lcd1.setMaximumHeight(int(round(12 * mm)))
        aw.lcd1.setMinimumWidth(int(round(36 * mm)))
        # the top row is as tall as the timer needs: at Artisan's 65 px the enlarged digits lost their bottom segment
        # (02:20 read as 'ПР:2П')
        margins = aw.level1layout.contentsMargins()
        aw.level1frame.setFixedHeight(max(65, int(round(11 * mm)) + margins.top() + margins.bottom()))
        self.panel.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        for config in DEFAULT_SECTIONS:
            if config['slider'] < len(aw.eventsliderdescriptionscale) and aw.eventsliderfactors[config['slider']] == 10:
                aw.eventsliderdescriptionscale[config['slider']] = config['label_scale']

        # what each line on the graph is: in the top row, in the room between the toolbar and the phase times, which was
        # empty. It takes what is left there and asks for none
        self.legend = GraphLegend(mm)
        spacer = 0 # where the top row's stretch is: after the toolbar, which is put in later, at the front
        for i in range(aw.level1layout.count()):
            item = aw.level1layout.itemAt(i)
            if item is not None and item.spacerItem() is not None:
                spacer = i
                break
        aw.level1layout.insertWidget(spacer, self.legend, 1)
        aw.level1layout.insertSpacing(spacer, int(round(4 * mm)))
        # beside the timer, which counts up: the time left to the DROP the roast is aimed at
        aw.level1layout.insertWidget(max(0, aw.level1layout.indexOf(aw.lcd1widget)), self.assist.time_left_label)
        aw.qmc.redraw_hooks.append(self.style_background_events)
        self.off_guard = OffGuard(aw)
        # the line of messages under the graph ('AUTO: drum 30', 'Hold Stop to ...', 'Roast saved: ...') is where the
        # app answers a tap: at 1.6 mm it was not read
        # (as a font, not a style: Artisan gives the line its style anew with every message)
        aw.messagelabel.setFont(theme_font(3.2 * self.mm))
        # what the graph's axes are, written on it; the scale of the fan and drum steps up to the highest speed there
        # is a button for
        self.axis_labels = AxisLabels(aw.qmc, lambda: max((int(v) for s in self.sections for v in s.preset_buttons), default=0))
        self.graph_look = GraphLook(aw.qmc)
        self.style_top_row()
        self.readings_always_on()
        if layout_version < LAYOUT_VERSION:
            self.apply_layout_defaults(layout_version)
            settings.setValue('TouchControls/layoutVersion', LAYOUT_VERSION)

        # part of the main layout, right of the graph (a dock widget would be placed by the window state restored before)
        aw.midlayout.addWidget(self.panel)
        self.left_handed = bool(QSettings().value('TouchControls/leftHanded', False, type=bool))
        self.place_for_hand()
        self.panel.setVisible(self.enabled and bool(self.sections))
        self.show_panel_parts()

        # write outcomes from the MODBUS thread
        self.relay = WriteRelay()
        self.relay.written.connect(self.on_write)
        aw.modbus.write_listeners.append(self.relay.written.emit)

        self.action = QAction(QApplication.translate('Menu', 'Touch Controls'), aw)
        self.action.setCheckable(True)
        self.action.setChecked(self.panel.isVisible())
        self.action.triggered.connect(self.toggle)
        self.preset_action = QAction(QApplication.translate('Menu', 'Roast Screen Display Preset'), aw)
        self.preset_action.triggered.connect(lambda _=False: self.apply_display_preset())
        self.hand_action = QAction(QApplication.translate('Menu', 'Touch Controls on the Left (left-handed)'), aw)
        self.hand_action.setCheckable(True)
        self.hand_action.setChecked(self.left_handed)
        self.hand_action.triggered.connect(self.set_left_handed)
        self.ensure_menu()

        # keep the bottom rows out of the taskbar strip, also after the window was moved, resized or maximized
        self.taskbar = taskbar_edge()
        self.margin:int|None = None
        self.was_roasting = False
        aw.installEventFilter(self)
        self.update_bottom_margin()
        self.hold_dashboard()

        if preset_version < PRESET_VERSION:
            QTimer.singleShot(1500, self.offer_display_preset)

        self.timer = QTimer(aw)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(500)
        self.refresh()

    # the readings across the top of the panel: Artisan's LCD column turned on its side (the same LCDs, updated and
    # clickable as before: curve on/off, tare), in a row of fixed height so that nothing under it ever moves
    def make_readings(self, mm:float) -> QFrame:
        aw = self.aw
        row = QFrame()
        row.setObjectName('readingsRow')
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        lcds = aw.lcdFrame.layout()
        if isinstance(lcds, QBoxLayout):
            lcds.setDirection(QBoxLayout.Direction.LeftToRight)
            lcds.setSpacing(int(round(1.5 * mm)))
            lcds.setContentsMargins(0, 0, 0, 0)
            for i in range(lcds.count()):
                item = lcds.itemAt(i)
                w = item.widget() if item is not None else None
                if w is not None:
                    lcds.setAlignment(w, Qt.AlignmentFlag.AlignVCenter)
        aw.midlayout.removeWidget(aw.lcdFrame)
        aw.lcdFrame.setParent(row)
        aw.lcdFrame.setContentsMargins(0, 0, 0, 0)
        aw.lcdFrame.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        layout.addStretch(1)
        layout.addWidget(aw.lcdFrame, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addStretch(1)
        self.readings_height = int(round(15.5 * mm))
        row.setFixedHeight(self.readings_height)
        self.readings_row = row
        return row

    # the row over the graph in the panel's typeface: the timer and the phase times as numbers (not as seven segments),
    # ON, OFF, START as the panel's buttons
    def style_top_row(self) -> None:
        aw = self.aw
        aw.lcd1.set_numerals(CONDENSED)
        for lcd in (aw.TPlcd, aw.DRYlcd, aw.FCslcd, aw.AUClcd):
            lcd.set_numerals(CONDENSED, plain=True)
        small, label = theme_font(2.6 * self.mm), theme_font(3.0 * self.mm)
        for w in (aw.TP2DRYlabel, aw.DRY2FCslabel):
            w.setFont(small)
        for w in (aw.TPlabel, aw.DRYlabel, aw.FCslabel, aw.AUClabel):
            w.setFont(label)
        aw.roastLevelLabel.setFont(theme_font(3.0 * self.mm, condensed=True))
        aw.roastLevelValue.setFont(theme_font(2.8 * self.mm, True))
        # (the badge has a fixed size: its texts change with every reading)
        aw.roastLevelLabel.setFixedHeight(QFontMetrics(aw.roastLevelLabel.font()).height())
        T.top_size = (int(round(16 * self.mm)), int(round(8.5 * self.mm)), int(round(3.4 * self.mm)))
        for button, kind in ((aw.buttonONOFF, 'ON' if aw.qmc.flagon else 'OFF'), (aw.buttonSTARTSTOP, 'STOP'), (aw.buttonRESET, 'RESET')):
            button.setStyleSheet(push_button_style(bool(aw.simulator), kind, aw.main_button_min_height, aw.main_button_min_width,
                aw.button_font_size, aw.button_border_radius))

    # the window turned from dark to light or back (another theme): everything is styled again
    def follow_theme(self) -> None:
        dark = is_dark(self.aw.qmc.palette.get('canvas', ''))
        if dark == T.dark:
            return
        T.use(dark)
        self.assist.apply_styles()
        for s in self.sections:
            s.restyle()
        self.style_top_row()
        self.legend.update()

    # The readings larger than Artisan has them (35 px tall, 16 px a digit): as tall as the row allows, and as wide as
    # the panel has room for the ones shown. Artisan sets their size anew when the decimals or the channels change, so
    # this is looked at with every refresh and done again when it no longer holds
    def size_readings(self) -> None:
        aw = self.aw
        lcds = [aw.lcd2, aw.lcd3, aw.lcd4, aw.lcd5, aw.lcd6, aw.lcd7, *aw.extraLCD1, *aw.extraLCD2]
        shown = max(1, sum(1 for lcd in lcds if lcd.isVisible()))
        spacing = int(round(1.5 * self.mm))
        room = self.inner_width - (shown - 1) * spacing # the columns' width: the readings never widen the panel
        # BT is what a roast is run by: it has the most room and the largest number, then the rate of rise, then ET;
        # the extra channels are looked at now and then
        shares:dict[QWidget, float] = {aw.lcd3: 1.24, aw.lcd5: 1.04, aw.lcd2: 1.04}
        total = max(1.0, sum(shares.get(lcd, 0.9) for lcd in lcds if lcd.isVisible()))
        def width_of(lcd:QWidget) -> int:
            return max(80, min(int(round(36 * self.mm)), int(room * shares.get(lcd, 0.9) / total)))
        width, height = width_of(aw.lcd3), int(round(10.8 * self.mm))
        if self.readings_sized == (width, height) and all(lcd.minimumWidth() == width_of(lcd) and lcd.minimumHeight() == height for lcd in lcds if lcd.isVisible()):
            return
        self.readings_sized = (width, height)
        for lcd in lcds:
            lcd.setFixedSize(width_of(lcd), height)
            lcd.set_numerals(CONDENSED, scale=1.0 if lcd is aw.lcd3 else (0.84 if lcd in shares else 0.68))
        for label in aw.lcdFrame.findChildren(QLabel):
            label.setFont(theme_font(2.5 * self.mm, True, True))

    # An extra reading's number has the colour of its curve, as its caption has and as BT's, ET's and the rate of
    # rise's numbers have (Artisan gives the numbers of all the extra readings one colour): the exhaust temperature
    # is one colour wherever it shows. A reading with no curve on the graph stays quiet. Looked at with every
    # refresh: the colours and which curves are shown can be changed in Artisan's dialogs
    def color_extra_readings(self) -> None:
        aw, qmc = self.aw, self.aw.qmc
        own = own_colors(str(qmc.palette.get('background', '')))
        for lcds, colors, shown in ((aw.extraLCD1, qmc.extradevicecolor1, aw.extraCurveVisibility1),
                (aw.extraLCD2, qmc.extradevicecolor2, aw.extraCurveVisibility2)):
            for i, lcd in enumerate(lcds):
                lcd.set_ink(str(colors[i])[:7] if own and i < len(colors) and i < len(shown) and shown[i] else '')

    # Which side the panel is on. Right of the graph, with the fan and the drum at the screen's edge, suits the right
    # hand; View > 'Touch Controls on the Left' mirrors it for the left hand: the panel left of the graph, the fan and
    # the drum at the left edge. QSettings TouchControls/leftHanded
    def place_for_hand(self) -> None:
        layout = self.aw.midlayout
        layout.removeWidget(self.panel)
        if self.left_handed:
            layout.insertWidget(0, self.panel)
        else:
            layout.addWidget(self.panel)
        self.columns.setDirection(QBoxLayout.Direction.RightToLeft if self.left_handed else QBoxLayout.Direction.LeftToRight)

    def set_left_handed(self, on:bool = False) -> None:
        self.left_handed = bool(on)
        QSettings().setValue('TouchControls/leftHanded', self.left_handed)
        if self.hand_action.isChecked() != self.left_handed:
            self.hand_action.setChecked(self.left_handed)
        self.place_for_hand()

    # The background roast's fan and drum steps, as Artisan draws them with 'background events' on: restyled after each
    # redraw as its temperature curves are, dashed and thinner, with no markers. Dashed is the background roast,
    # whatever the line; solid is this one
    def style_background_events(self) -> None:
        qmc = self.aw.qmc
        for line in (qmc.l_backgroundeventtype1dots, qmc.l_backgroundeventtype2dots, qmc.l_backgroundeventtype3dots,
                qmc.l_backgroundeventtype4dots):
            if line is not None and not getattr(line, 'touch_styled', False):
                try:
                    line.set_linestyle((0, (5, 3)))
                    line.set_linewidth(max(1.2, 0.6 * float(line.get_linewidth())))
                    line.set_marker('None')
                    line.set_alpha(0.9)
                    line.touch_styled = True # type: ignore[attr-defined] # once per line: Artisan makes them anew with each redraw
                except Exception as e: # pylint: disable=broad-except
                    _log.debug(e)

    # the readings are always shown: View > Readings is gone, as is its shortcut X (a stray key press hid them)
    def readings_always_on(self) -> None:
        aw = self.aw
        aw.readingsAction.setShortcut('')
        aw.readingslcdsflags = [1, 1, 1] # shown off, while ON and while recording
        aw.showLCDs(changeDefault=False)

    # layout defaults of this build, applied once per LAYOUT_VERSION (they stay changeable): the sliders hidden, as
    # the panel sets fan and drum; View > Sliders still shows them, and that choice is then kept
    def apply_layout_defaults(self, applied:int = 0) -> None:
        aw = self.aw
        if applied < 1:
            aw.eventslidersflags = [0, 0, 0] # hidden off, while ON and while recording
            aw.hideSliders(changeDefault=False)
            # the custom buttons row too, when all it holds are the panel's Run/Stop (Fan On, Fan Off, ...): the panel
            # clicks those buttons itself, which works as well while they are hidden. View > Buttons shows them again
            panel_labels = {label for s in self.sections for label in s.labels.values()}
            labels = {b.text().replace('\n', ' ').strip() for b in aw.buttonlist}
            if self.sections and labels and labels <= panel_labels:
                aw.extraeventsbuttonsflags = [0, 0, 0]
                aw.hideExtraButtons(changeDefault=False)
        if applied < 2:
            # the background roast's fan and drum steps drew a second set of step lines over the bottom of the graph,
            # under the live ones and the RoR curve (roast #161); its temperature curves and marks are kept
            aw.qmc.backgroundeventsflag = False
        if applied < 3:
            # back on, drawn so that they are told apart (style_background_events): to repeat a roast, when the fan,
            # the drum and the elements were changed in it has to be seen, not only cued
            aw.qmc.backgroundeventsflag = True
        if applied < 4:
            # Artisan's own small notes at the marks of the roast under way ('DE 1:28', '153.0', 'TP 1:10') say what
            # the flags say now, twice over the curves; the background roast keeps its notes (Config > Curves > UI
            # brings them back)
            aw.qmc.annotationsflag = 0

    # Artisan 5 shows its dashboard in place of the graph by itself: at start without a last profile, after every
    # RESET, at ON with KeepON. At the roaster that hid the graph and the background roast chosen in the roast setup
    # until START. While the panel is shown, the dashboard comes up only when asked for: the toolbar's Dashboard
    # button, Shift+Space or ESC (they toggle it), or an Artisan command
    def hold_dashboard(self) -> None:
        dashboard = getattr(self.aw, 'dashboard', None)
        if dashboard is None:
            return
        show, toggle = dashboard.show_dashboard, dashboard.toggle_dashboard
        asked = [False]

        def toggle_when_asked() -> None:
            asked[0] = True
            try:
                toggle()
            finally:
                asked[0] = False

        def show_when_asked() -> None:
            if asked[0] or self.panel.isHidden():
                show()

        # the toolbar, the keys and toggle_dashboard() itself call these through the instance, so they pass by here;
        # the Artisan command's signal is bound to the original show and is not held
        setattr(dashboard, 'toggle_dashboard', toggle_when_asked) # noqa: B010
        setattr(dashboard, 'show_dashboard', show_when_asked) # noqa: B010

    # the readings of the channels the panel shows itself (the fan and drum drives' actual speed) are left out of the
    # readings while the panel is shown: the same number three times over is noise while roasting
    def hide_duplicate_readings(self) -> None:
        aw = self.aw
        if self.panel.isHidden():
            return
        names = {s.name.lower() for s in self.sections}
        names |= {str(aw.qmc.etypes[s.n]).lower() for s in self.sections if s.n < len(aw.qmc.etypes)}
        for i in range(min(len(aw.qmc.extradevices), len(aw.extraLCDframe1))):
            for frame, name in ((aw.extraLCDframe1[i], aw.qmc.extraname1[i]), (aw.extraLCDframe2[i], aw.qmc.extraname2[i])):
                if frame.isVisible() and aw.qmc.device_name_subst(name).strip().lower() in names:
                    frame.setVisible(False)

    # the lines drawn on the graph, as the legend names them: (how the line looks, its colour, what it is, its row).
    # One row for this roast's curves, one for the background roast's (dashed), one for the fan's and the drum's steps
    # and the elements' bars
    def legend_items(self) -> list[tuple[str, str, str, int]]:
        aw, qmc = self.aw, self.aw.qmc
        items:list[tuple[str, str, str, int]] = []
        try:
            if qmc.BTcurve:
                items.append(('thick', str(qmc.palette['bt']), 'BT beans', 0))
            if qmc.ETcurve:
                items.append(('solid', str(qmc.palette['et']), 'ET air', 0))
            if qmc.DeltaBTflag:
                items.append(('solid', str(qmc.palette['deltabt']), 'ΔBT rise/min', 0))
            if qmc.DeltaETflag:
                items.append(('solid', str(qmc.palette['deltaet']), 'ΔET rise/min', 0))
            for i in range(len(qmc.extradevices)):
                for shown, colors, names in ((aw.extraCurveVisibility1, qmc.extradevicecolor1, qmc.extraname1),
                        (aw.extraCurveVisibility2, qmc.extradevicecolor2, qmc.extraname2)):
                    if i < len(shown) and shown[i] and i < len(colors) and i < len(names):
                        items.append(('thin', str(colors[i]), qmc.device_name_subst(names[i]).strip(), 0))
            if qmc.background and qmc.backgroundpath:
                bg = self.assist.background_entry()
                name = f"#{bg['name'].split(' ')[0]}" if bg is not None else 'Background'
                for drawn, color, what in ((qmc.backgroundBTcurve, qmc.backgroundbtcolor, 'BT'), (qmc.backgroundETcurve, qmc.backgroundmetcolor, 'ET'),
                        (qmc.DeltaBTBflag, qmc.backgrounddeltabtcolor, 'ΔBT'), (qmc.DeltaETBflag, qmc.backgrounddeltaetcolor, 'ΔET')):
                    if drawn:
                        items.append(('dashed', str(color), f'{name} {what}', 1))
                if qmc.backgroundeventsflag: # its fan and drum steps, and its elements in the lanes
                    for s in self.sections:
                        if s.n < len(qmc.showEtypes) and qmc.showEtypes[s.n]:
                            items.append(('dashstep', s.event_color(), f'{name} {s.name}', 1))
            for s in self.sections:
                if s.n < len(qmc.showEtypes) and qmc.showEtypes[s.n]:
                    items.append(('step', s.event_color(), s.name, 2))
            if self.assist.elements_bar.isVisible():
                items.append(('bar', '#e05a3c', 'Element on', 2))
            if qmc.background and qmc.backgroundpath and any(self.assist.lanes.background_periods()):
                bg = self.assist.background_entry() # the pale strip along the bottom of an element's lane
                items.append(('strip', BACKGROUND_COLOR, (f"#{bg['name'].split(' ')[0]}" if bg is not None else 'Background') + ' element', 2))
        except Exception as e: # pylint: disable=broad-except
            _log.debug(e)
        return items

    def refresh(self) -> None:
        self.ensure_menu()
        self.follow_theme()
        self.keep_toolbar_compact()
        self.roast_toolbar()
        self.hide_duplicate_readings()
        self.size_readings()
        self.color_extra_readings()
        self.legend.set_items(self.legend_items())
        self.assist.refresh() # also records the element state at CHARGE when the panel is hidden
        if self.panel.isVisible():
            for s in self.sections:
                s.refresh()
            self.fit_width()

    # the plot toolbar left of the element buttons would otherwise take up spare width in the top row and give it back
    # when the phase LCDs appear at START, moving the element buttons; it is rebuilt on some UI changes, so checked again
    # Since Artisan 5 (its Dashboard button and Lines button), the toolbar also shows its overflow button once the
    # coordinates text at its end changes, and keeps it, although every button fits: a 12 px button laid over the
    # right edge of Zoom and Lines, in the way of a tap on them. Capped at 0x0 it takes no room and no tap; the
    # toolbar gets the width all its buttons need, so nothing goes to the overflow menu.
    def keep_toolbar_compact(self) -> None:
        ntb = getattr(self.aw, 'ntb', None)
        if ntb is None:
            return
        if ntb.sizePolicy().horizontalPolicy() != QSizePolicy.Policy.Maximum:
            policy = ntb.sizePolicy()
            policy.setHorizontalPolicy(QSizePolicy.Policy.Maximum)
            ntb.setSizePolicy(policy)
        ext = ntb.findChild(QToolButton, 'qt_toolbar_ext_button')
        if ext is not None and ext.maximumWidth() != 0:
            ext.setMaximumSize(0, 0)

    # while the roaster is on, Back, Forward, Pan and Zoom in the plot toolbar take no taps: in roast #161 a tap on Pan
    # before the roast left the graph in pan mode for the whole roast (a touch on the graph then moved it). They are
    # greyed, not hidden, so the toolbar keeps its width; they work again once the roaster is off, to look at the roast.
    # A pan or zoom mode still on is ended at ON
    def roast_toolbar(self) -> None:
        ntb = getattr(self.aw, 'ntb', None)
        actions = getattr(ntb, '_actions', None)
        if ntb is None or not isinstance(actions, dict):
            return
        roasting = bool(self.aw.qmc.flagon) and not self.panel.isHidden()
        if roasting and not self.was_roasting:
            mode = str(getattr(ntb, 'mode', ''))
            try:
                if mode == 'pan/zoom':
                    ntb.pan()
                elif mode == 'zoom rect':
                    ntb.zoom()
            except Exception as e: # pylint: disable=broad-except
                _log.exception(e)
        self.was_roasting = roasting
        for name in ('back', 'forward', 'pan', 'zoom'):
            action = actions.get(name)
            if isinstance(action, QAction) and action.isEnabled() == roasting:
                action.setEnabled(not roasting)

    # wide enough for the content plus a scrollbar, so the content is never cut off on the right should it scroll
    def fit_width(self) -> None:
        scrollbar = self.panel.verticalScrollBar()
        width = max(self.min_width, self.content.minimumSizeHint().width()) + (scrollbar.sizeHint().width() if scrollbar is not None else 0)
        if self.panel.minimumWidth() != width:
            self.panel.setFixedWidth(width)

    # the View menu is rebuilt on a UI mode change; add the actions again when they are missing
    def ensure_menu(self) -> None:
        menu = self.aw.viewMenu
        if menu is not None and self.aw.readingsAction in menu.actions():
            menu.removeAction(self.aw.readingsAction) # the readings are always shown, across the top of the panel
        if menu is not None and self.action not in menu.actions():
            menu.addSeparator()
            menu.addAction(self.action)
            menu.addAction(self.preset_action)
            menu.addAction(self.hand_action)
            for a in extra_menu_actions:
                menu.addAction(a)

    def on_write(self, slave:int, register:int, _value:int, ok:bool) -> None:
        for s in self.sections:
            s.on_write(slave, register, ok)

    def toggle(self, checked:bool = False) -> None:
        self.panel.setVisible(checked and bool(self.sections))
        self.show_panel_parts()
        QSettings().setValue('TouchControls/enabled', checked)

    # the element buttons and the mark button come and go with the panel; Artisan's row of mark buttons under the graph
    # is shown instead while recording without the panel
    def show_panel_parts(self) -> None:
        aw = self.aw
        on = not self.panel.isHidden()
        aw.markButtonsOnPanel = on
        aw.lowerbuttondialog.setVisible(bool(aw.qmc.flagstart) and not on)

    @override
    def eventFilter(self, obj:QObject|None, event:QEvent|None) -> bool: # pylint: disable=invalid-name
        if obj is self.aw and event is not None and event.type() in {QEvent.Type.Resize, QEvent.Type.Move, QEvent.Type.WindowStateChange}:
            QTimer.singleShot(0, self.update_bottom_margin)
        return False

    # the part of the window that lies in the strip an auto-hidden bottom taskbar slides over is kept free
    def update_bottom_margin(self) -> None:
        margin = self.fixed_margin
        if margin < 0:
            margin = 0
            screen = self.aw.screen()
            if screen is not None and self.taskbar in {None, 'bottom'}:
                geometry, available = screen.geometry(), screen.availableGeometry()
                if available.bottom() >= geometry.bottom() - 1: # the taskbar does not reserve space: it is shown over windows
                    strip_top = geometry.bottom() - TASKBAR_PX
                    margin = max(0, min(TASKBAR_PX, self.aw.frameGeometry().bottom() - strip_top))
        if margin != self.margin:
            self.margin = margin
            layout = self.aw.main_widget.layout()
            if layout is not None:
                m = layout.contentsMargins()
                layout.setContentsMargins(m.left(), m.top(), m.right(), margin)

    def offer_display_preset(self) -> None:
        box = QMessageBox(self.aw)
        box.setObjectName('touchPresetPrompt')
        box.setWindowTitle(QApplication.translate('Message', 'Roast screen display preset'))
        box.setText(QApplication.translate('Message', 'Apply the roast screen display preset?\n\n'
            'The window and the graph in the panel\'s warm colours, thicker BT/ET/RoR curves in colours that can be told apart, '
            'the background roast dashed, temperature axis '
            '50-240 °C, 15 minute time axis, and fan/drum sliders in steps of 5. '
            'It can be applied later from View > Roast Screen Display Preset; Config > Themes brings another look back.'))
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        def answered(result:int) -> None:
            if result == QMessageBox.StandardButton.Yes:
                self.apply_display_preset()
            QSettings().setValue('TouchControls/presetVersion', PRESET_VERSION) # asked once per preset version
        box.finished.connect(answered)
        box.open()

    # the lines in colours that can be told apart (LINE_COLORS), each with the same colour wherever it shows: its
    # curve, the background roast's curve of the same kind (dashed, and less faint than before), its reading's LCD, and
    # for fan and drum the steps on the graph and their section in the panel
    def apply_line_colors(self) -> None:
        aw, qmc = self.aw, self.aw.qmc
        dark = QColor(str(qmc.palette.get('background', '#ffffff'))).lightnessF() < 0.5
        color = {role: pair[0 if dark else 1] for role, pair in LINE_COLORS.items()}
        qmc.palette['bt'] = qmc.backgroundbtcolor = color['bt']
        qmc.palette['et'] = qmc.backgroundmetcolor = color['et']
        qmc.palette['deltabt'] = qmc.backgrounddeltabtcolor = color['deltabt']
        qmc.backgrounddeltaetcolor = str(qmc.palette.get('deltaet', qmc.backgrounddeltaetcolor))
        qmc.BTbacklinestyle = qmc.ETbacklinestyle = qmc.BTBdeltalinestyle = qmc.ETBdeltalinestyle = '--'
        qmc.backgroundalpha = max(float(qmc.backgroundalpha), 0.6)
        if qmc.extradevicecolor1:
            qmc.extradevicecolor1[0] = color['extra']
        for s in self.sections:
            if s.name.lower() in color and s.n < len(qmc.EvalueColor):
                qmc.EvalueColor[s.n] = color[s.name.lower()]
        for tag in ('bt', 'et', 'deltabt'): # a reading's number has its line's colour
            aw.lcdpaletteB[tag], aw.lcdpaletteF[tag] = str(qmc.palette['canvas']), color[tag]
        aw.updateLCDcolors()
        aw.updateLCDproperties() # the extra readings' captions take the colour of their curve
        qmc.legendloc = 0 # Artisan's own legend, shown over the graph after a roast: the legend row names the lines

    # the window and the graph in the colours of the panel (touch_theme.GRAPH_PALETTE): dark if the window was dark
    def apply_graph_colors(self) -> None:
        aw, qmc = self.aw, self.aw.qmc
        dark = is_dark(qmc.palette.get('canvas', ''))
        for name, pair in GRAPH_PALETTE.items():
            qmc.palette[name] = pair[0 if dark else 1]
        for tag in ('timer', 'deltaet', 'sv', 'phases'): # what has no line on the graph: cream, or quiet
            aw.lcdpaletteB[tag] = qmc.palette['canvas']
            aw.lcdpaletteF[tag] = qmc.palette['ylabel' if tag == 'sv' else 'text']
        aw.lcdpaletteB['rstimer'], aw.lcdpaletteF['rstimer'] = qmc.palette['canvas'], ('#a9c8f5' if dark else '#2c62b0') # the time since DROP: cool
        qmc.gridalpha, qmc.gridthickness = 0.22, 1.0
        qmc.temp_grid = qmc.time_grid = True
        qmc.glow = 1 # the lines glow a little on a dark graph
        aw.updateCanvasColors(checkColors=False)

    # thicker main curves, temperature and time axes fitted to this machine's roasts, sliders snapping to the step
    def apply_display_preset(self) -> None:
        qmc = self.aw.qmc
        try:
            self.apply_graph_colors()
            self.apply_line_colors()
            qmc.BTlinewidth = 4.0
            qmc.ETlinewidth = 3.0
            qmc.BTdeltalinewidth = 2.5
            if qmc.mode == 'C':
                qmc.ylimit_min, qmc.ylimit = 50, 240
            else:
                qmc.ylimit_min, qmc.ylimit = 120, 460
            qmc.resetmaxtime = 15 * 60
            qmc.endofx = max(qmc.endofx, 15 * 60)
            for s in self.sections:
                self.aw.eventslidercoarse[s.n] = 2 # step size 5
            self.aw.updateSlidersProperties()
            qmc.redraw(recomputeAllDeltas=False, forceRenewAxis=True)
            self.aw.sendmessage(QApplication.translate('Message', 'Roast screen display preset applied'))
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)


class GraphLegend(QWidget):
    """What each line on the graph is: a sample of the line as it is drawn (thick, thin, dashed, stepped, a bar) in its
    colour, and its name in the text colour. Painted in three rows over the width it is given: this roast's curves,
    the background roast's, and the controls. A name that does not fit is cut short."""

    ROWS: Final[int] = 3
    GAP: Final[int] = 8 # pixels of a column that are neither sample nor name: between the two, and after the name

    def __init__(self, mm:float) -> None:
        super().__init__()
        self.setObjectName('graph_legend')
        self.items:list[tuple[str, str, str, int]] = []
        self.setFont(theme_font(max(9.0, 9 * mm * 0.265), condensed=True)) # narrow: fourteen names beside the toolbar
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(self.ROWS * self.fontMetrics().lineSpacing() + 4)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def set_items(self, items:list[tuple[str, str, str, int]]) -> None:
        if items != self.items:
            self.items = items
            self.setToolTip(', '.join(name for _, _, name, _ in items))
            self.update()

    def labels(self) -> list[str]:
        return [name for _, _, name, _ in self.items]

    # the names that are painted cut short, at the width the legend has now
    def cut_short(self) -> list[str]:
        columns = max((sum(1 for item in self.items if item[3] == row) for row in range(self.ROWS)), default=0)
        if not columns:
            return []
        metrics = self.fontMetrics()
        text_w = self.width() / columns - self.sample_width(self.width() / columns) - self.GAP
        return [name for _, _, name, _ in self.items if metrics.horizontalAdvance(name) > text_w]

    def sample_width(self, column_w:float) -> float:
        return min(1.3 * self.fontMetrics().lineSpacing(), 0.25 * column_w)

    @override
    def paintEvent(self, a0:QPaintEvent|None) -> None: # pylint: disable=invalid-name,unused-argument
        if not self.items:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        metrics = self.fontMetrics()
        line_h = metrics.lineSpacing()
        columns = max(sum(1 for item in self.items if item[3] == row) for row in range(self.ROWS))
        column_w = self.width() / columns
        sample_w = self.sample_width(column_w)
        text_color = QColor(T.muted)
        placed = [0] * self.ROWS
        for kind, color, name, row in self.items:
            x, y = placed[row] * column_w, 2 + row * line_h
            placed[row] += 1
            mid = y + line_h / 2
            pen = QPen(QColor(color))
            pen.setWidthF({'thick': 4.0, 'solid': 2.5, 'thin': 1.5, 'dashed': 2.0, 'step': 2.0, 'dashstep': 1.5, 'bar': line_h * 0.55,
                'strip': line_h * 0.2}.get(kind, 2.0))
            if kind in {'dashed', 'dashstep'}:
                pen.setStyle(Qt.PenStyle.DashLine)
            if kind in {'bar', 'strip'}:
                pen.setCapStyle(Qt.PenCapStyle.FlatCap)
            painter.setPen(pen)
            if kind in {'step', 'dashstep'}:
                low, high, half = mid + line_h * 0.22, mid - line_h * 0.22, x + sample_w / 2
                painter.drawPolyline(QPolygonF([QPointF(x, low), QPointF(half, low), QPointF(half, high), QPointF(x + sample_w, high)]))
            else:
                painter.drawLine(QPointF(x, mid), QPointF(x + sample_w, mid))
            painter.setPen(text_color)
            text_w = max(0.0, column_w - sample_w - self.GAP)
            painter.drawText(QRectF(x + sample_w + self.GAP / 2, y, text_w, line_h), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                metrics.elidedText(name, Qt.TextElideMode.ElideRight, int(text_w)))
        painter.end()


def install(aw:'ApplicationWindow') -> None:
    global _instance # pylint: disable=global-statement
    if _instance is None and not aw.app.artisanviewerMode:
        try:
            _instance = TouchControls(aw)
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
