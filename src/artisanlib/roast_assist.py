#
# ABOUT
# Roast assistance for the touch panel:
#  - a guide that says where the roast is and what comes next, with targets from matched past roasts
#    (charge readiness, phase times against the background roast, first crack ETA, live development time and
#    ratio against the drop window, the roast level with the countdown to the next one, cool-down to a safe ET)
#  - left/center/right heating element buttons in the window's top bar: each switch is logged as an event, the on
#    periods are drawn as lanes on the graph (artisanlib/element_lanes.py); all three start on with every roast, and
#    the guide says so if one is off before the beans go in
#  - a one-tap charge preset for fan and drum
#  - always visible tiles for the bean, the green weight and the roasted weight (with the weight loss); tapping them
#    opens the roast setup and the weigh-out
#  - a roast setup dialog: name, bean, green weight and a background roast matched by bean and batch size
#  - roast plans per bean (artisanlib/bean_plans.py): targets and cues for a bean before there is a roast of it
#  - cues to repeat the background roast (artisanlib/roast_cues.py): its fan, drum and element moves, with the plan's
#    actions, as one list of what to do next: in the guide, on the control to tap, as a short list of what comes after,
#    and, with AUTO armed, done by the app for fan and drum
#  - a weigh-out dialog that subtracts the stored weight of the cooling container
#  - the tasting and grind-setting log (artisanlib/tasting_log.py)
#
# Configuration (QSettings group 'RoastAssist'): chargeET, chargeFan, chargeDrum, dtrMin, dtrMax, safeET, tare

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
import re
import sys
import html
import time
import bisect
import datetime
import logging
import threading
from typing import Final, Any, TYPE_CHECKING, override
from collections.abc import Callable

from PyQt6.QtCore import Qt, QObject, QRectF, QSettings, QSize, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QResizeEvent, QMouseEvent, QPaintEvent, QPainter, QPen, QFontMetrics
from PyQt6.QtWidgets import (QApplication, QFrame, QLabel, QPushButton, QVBoxLayout, QHBoxLayout, QGridLayout,
    QDialog, QComboBox, QLineEdit, QListWidget, QListWidgetItem, QSizePolicy, QButtonGroup, QScrollArea)

from artisanlib.hold_button import HoldButton
from artisanlib.bean_plans import (ACTION_ETA_SHOWN, BeanPlans, at_level, default_path as bean_plans_path,
    describe as describe_plan, due_in, next_action, note as plan_note_text, outcome as plan_outcome, save_lesson, scaled as scaled_plan, summary as plan_summary,
    time_to)
from artisanlib.element_lanes import ELEMENTS, ELEMENTS_EVENT_TYPE, ElementLanes, state_text
from artisanlib.roast_cues import (ELEMENT_NAMES, background_cues, controls_of, describe as describe_sets, merged as merged_actions,
    settled as cue_settled, tags as action_tags, time_on, urgency, when_tag)
from artisanlib.stage_marks import StageMarks
from artisanlib.roast_history import RoastHistory, normalize_bean
from artisanlib.roast_level import ROAST_LEVELS, ROAST_LEVEL_ETA_WARN, ROAST_LEVEL_ETA_SHOWN
from artisanlib.touch_theme import T, SANS, CONDENSED, RADIUS, CARD_RADIUS, raised, filled, resting, dialog_style, dialog_room, font as theme_font
from artisanlib.tasting_log import TastingLog, TastingDialog, default_path as tasting_log_path
from artisanlib.util import getDataDirectory

if TYPE_CHECKING:
    from artisanlib.main import ApplicationWindow # pylint: disable=unused-import

_log: Final[logging.Logger] = logging.getLogger(__name__)

FC_BT_DEFAULT: Final[float] = 188.0 # BT at first crack when no history is available
WEIGHT_PRESETS: Final[list[int]] = [1200, 1400, 1800, 2000] # until the roast history has batch sizes of its own
GUIDE_LINES: Final[int] = 6 # the guide's least height in lines: it never pushes the panel's buttons up or down
ACTION_ROWS: Final[int] = 5 # the list of what is to do under the guide: this many moves, one a row
RECENT_BEANS: Final[int] = 6 # beans offered as buttons under the bean field of the roast setup
RECENT_BEAN_CHARS: Final[int] = 30 # of a bean's name on its button
# AUTO: how long a change the app is about to make to the fan or the drum is announced before it is made. A tap on AUTO
# in that time stops it and disarms; a tap on that control leaves the control to the operator
CUE_REPEAT_S: Final[float] = 15.0 # the sound for something the operator has to do is repeated this often while it is not done
CUE_GAP_S: Final[float] = 4.0 # two things due at the same moment are heard as one
# an alert by how hard it is asked for (roast_cues.urgency): its sound, and how often it is repeated (seconds)
ALERT_SOUNDS: Final[tuple[str, ...]] = ('manual', 'manual2', 'manual3')
ALERT_REPEAT_S: Final[tuple[float, ...]] = (CUE_REPEAT_S, 8.0, 4.0)
DROP_ALERT: Final[int] = -1 # the alert for the DROP the roast is aimed at, among the actions' indexes
# The cooling fan (a switch on the roaster) is to be running before the beans come out: it is asked for this long before
# the DROP the roast is aimed at, in every roast, like a plan's action. The app cannot see that fan, so a tap on the list
# says it is on. A plan with an action of its own for it ('Cooling fan on') decides when instead
COOLING_ALERT: Final[int] = -2
COOLING_LEAD_S: Final[float] = 60.0
COOLING_ACTION: Final[dict[str, Any]] = {'do': 'COOLING FAN ON', 'at': 'DROP − 1:00', 'from': 'app', 'sets': {}, 'elements': {}, 'builtin': True}


def is_drop_action(action:dict[str, Any]) -> bool:
    return not controls_of(action) and 'drop' in str(action['do']).lower()


def cooling_place(actions:list[dict[str, Any]]) -> int|None:
    """Where in the list of what is to do the cooling fan belongs: before the first action that says to drop, else at the
    end. None if the list has an action for the cooling fan already (the plan's own)."""
    if any('cooling' in str(action['do']).lower() for action in actions):
        return None
    return next((n for n, action in enumerate(actions) if is_drop_action(action)), len(actions))
PREHEAT_ETA_MAX_S: Final[float] = 3600.0 # a time to the charge temperature longer than this is not shown
# What is heard, as (frequency in Hz, milliseconds) tones. Each kind has a shape of its own, so that it is known
# without looking: three rising tones for something to do by hand now, two for 'ready', one short one for a change
# AUTO is about to make, two falling ones when AUTO stops itself
SOUNDS: Final[dict[str, tuple[tuple[int, int], ...]]] = {
    'manual': ((880, 140), (1175, 140), (1568, 280)),
    'ready': ((784, 160), (1047, 320)),
    'auto': ((1175, 120),),
    'manual2': ((988, 110), (1319, 110), (1760, 110), (2093, 280)),
    'manual3': ((1760, 90), (2093, 90), (1760, 90), (2093, 90), (1760, 90), (2093, 240)),
    'stopped': ((440, 200), (330, 420)),
    'saved': ((659, 140), (988, 420)),
}
AUTO_REARM_S: Final[float] = 2.0 # a tap this soon after the tap that stopped AUTO does not arm it again
AUTO_NOTICE_S: Final[float] = 12.0 # how long the AUTO button says what it just did, or why it stopped itself
AUTO_DELAY_S: Final[float] = 5.0
# the roast marks in the order they are made, as one large button that always shows the next one:
# (timeindex slot, label, what it starts, Artisan's own mark function, color)
MARK_STEPS: Final[list[tuple[int, str, str, str, str]]] = [
    (0, 'CHARGE', 'auto when the beans go in', 'markCharge', '#566b82'),
    (1, 'DRY END', 'starts Maillard', 'markDryEnd', '#e3b341'),
    (2, 'FIRST CRACK', 'starts development', 'mark1Cstart', '#b0522a'),
    (6, 'DROP', 'starts cooling', 'markDrop', '#2f8049'),
    (7, 'COOL END', 'ends the roast', 'markCoolEnd', '#2f6fa8'),
]
# after a mark the button shows it done, and takes no tap, for this long: a double tap (or a tap just as CHARGE or
# DROP is detected automatically) never marks the next event as well
UNDO_MARKS: Final[tuple[tuple[int, str, str], ...]] = ((0, 'CHARGE', 'markCharge'), (1, 'DRY END', 'markDryEnd'),
    (2, '1ST CRACK', 'mark1Cstart'), (4, '2ND CRACK', 'mark2Cstart'), (6, 'DROP', 'markDrop'), (7, 'COOL END', 'markCoolEnd'))
MARK_LOCK_S: Final[float] = 6.0
SECOND_COLOR: Final[str] = '#7a4226' # second crack: darker than first crack
TARE_DEFAULT: Final[float] = 1246.0 # the FZ94 cooling container, until a weigh-out stores another weight
# the height of the panel's buttons in mm: the panel has the screen's whole height for its two columns, and a taller
# button is a surer tap (it was 9 to 10 mm while everything shared one column)
BUTTON_MM: Final[float] = 12.5
AUTO_TIP: Final[str] = ('AUTO: while armed, the app sets the fan and the drum itself, at the moments of the plan\'s actions and of '
    'the background roast\'s moves. Each change is announced on this button for 5 seconds before it is made.\n\n'
    'Tap to arm (after START), tap again to stop: what was announced is then not made. A tap on a fan or drum button '
    'while a change to it is announced leaves that control to you.\n\n'
    'It makes only what becomes due while it is armed, and only values within the presets. It makes nothing while a '
    'dialog is open. It switches itself off at DROP, at OFF, with every new roast, when a command to a drive is not '
    'confirmed, and when the plan or the background roast changes. It never starts or stops a drive and cannot switch '
    'the heating elements.')
# The guide has a fixed height, and with a plan's action it may have more to say than fits. guide_text() marks what can
# go: between SPARE_FIRST and SPARE_END what goes first (a reference time, the general cue), between SPARE_NEXT and
# SPARE_END what goes if that is not enough. The phase, the action and the countdowns always stay
SPARE_FIRST: Final[str] = '\x01'
SPARE_NEXT: Final[str] = '\x03'
SPARE_END: Final[str] = '\x02'
UNIT_GRAMS: Final[dict[str, float]] = {'g': 1.0, 'kg': 1000.0, 'lb': 453.592, 'oz': 28.3495}


def grams_per_unit(unit:Any) -> float:
    return UNIT_GRAMS.get(str(unit).lower(), 1.0)


def mmss(seconds:float|None) -> str:
    if seconds is None:
        return '--:--'
    s = max(0, int(round(seconds)))
    return f'{s // 60}:{s % 60:02d}'


# Beside a time that counts up, in brackets, the time left to its target: '(−2:25)', and '(+0:20)' once past it
def time_left(left:float|None) -> str:
    if left is None:
        return ''
    return f'(−{mmss(left)})' if left >= 0 else f'(+{mmss(-left)})'


_sound_lock: Final[threading.Lock] = threading.Lock() # one sound at a time: two at once are heard as neither

# the tones of one sound, one after the other (blocking: run in a thread of its own)
def play_tones(tones:tuple[tuple[int, int], ...]) -> None:
    if sys.platform == 'win32':
        try:
            import winsound # pylint: disable=import-outside-toplevel
            with _sound_lock:
                for frequency, ms in tones:
                    winsound.Beep(frequency, ms) # pylint: disable=no-member # pylint can't see winsound's members
                time.sleep(0.25) # a breath before the next sound
        except Exception as e: # pylint: disable=broad-except
            _log.info('sound: %s', e)


def last_value(values:list[Any]) -> float|None:
    for v in reversed(values[-5:]):
        if isinstance(v, (int, float)) and v != -1:
            return float(v)
    return None


class Tile(QPushButton):
    """A tap target showing a small caption over a large value; a long value is cut short, never widening the panel."""

    def __init__(self, name:str, caption:str, tip:str) -> None:
        super().__init__()
        self.setObjectName(name)
        self.setToolTip(tip) # also names the tap in the interaction log
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.caption = QLabel(caption)
        self.caption.setObjectName(f'{name}_caption')
        self.value = QLabel()
        self.value.setObjectName(f'{name}_value')
        self.full_value = ''
        for label in (self.caption, self.value):
            label.setTextFormat(Qt.TextFormat.PlainText) # they show names from roast files: never as markup
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 2, 1, 2)
        layout.setSpacing(0)
        layout.addWidget(self.caption)
        layout.addWidget(self.value)
        # a tile shows a value and opens a dialog: the mark in its corner says the second
        self.opens = QLabel('›', self)
        self.opens.setObjectName(f'{name}_opens')
        self.opens.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.opens.adjustSize()

    def show_values(self, caption:str, value:str, attention:bool = False) -> None:
        if self.caption.text() != caption:
            self.caption.setText(caption)
        if self.full_value != value:
            self.full_value = value
            self.elide()
        if self.property('attention') != attention:
            self.setProperty('attention', attention)
            for w in (self, self.value):
                style = w.style()
                if style is not None:
                    style.unpolish(w)
                    style.polish(w)

    def elide(self) -> None:
        width = self.value.width() if self.value.width() > 10 else self.width() - 6
        self.value.setText(self.value.fontMetrics().elidedText(self.full_value, Qt.TextElideMode.ElideRight, max(width, 10)))
        self.value.setToolTip(self.full_value)

    @override
    def resizeEvent(self, a0:QResizeEvent|None) -> None: # pylint: disable=invalid-name
        super().resizeEvent(a0)
        self.elide()
        self.opens.adjustSize()
        self.opens.move(self.width() - self.opens.width() - 5, 1)


class AutoButton(QPushButton):
    """The AUTO button. While it is armed (checked) a dashed border runs around it: something that moves says
    'this is running' where a colour alone says 'this is on', and it is seen from the corner of the eye."""

    def __init__(self) -> None:
        super().__init__()
        self.phase = 0.0
        self.runner = QTimer(self)
        self.runner.setInterval(70)
        self.runner.timeout.connect(self.step)
        self.toggled.connect(self.run)

    def run(self, on:bool) -> None:
        if on and not self.runner.isActive():
            self.runner.start()
        elif not on:
            self.runner.stop()
        self.update()

    def step(self) -> None:
        self.phase = (self.phase + 1.5) % 24
        self.update()

    @override
    def paintEvent(self, a0:QPaintEvent|None) -> None: # pylint: disable=invalid-name
        super().paintEvent(a0)
        if not self.isChecked():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # dark on the armed button's amber; amber on the white it has while a change is announced
        pen = QPen(QColor(T.attention_fill) if self.property('announcing') else QColor(T.on_attention))
        pen.setWidthF(3.0)
        pen.setDashPattern([4.0, 4.0])
        pen.setDashOffset(-self.phase)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(4.5, 4.5, -4.5, -4.5), RADIUS - 4, RADIUS - 4)
        painter.end()


class TapLabel(QLabel):
    """Flat text that takes a tap."""

    def __init__(self) -> None:
        super().__init__()
        self.on_tap:Callable[[], None]|None = None

    @override
    def mouseReleaseEvent(self, ev:QMouseEvent|None) -> None: # pylint: disable=invalid-name
        super().mouseReleaseEvent(ev)
        if self.on_tap is not None and ev is not None and self.rect().contains(ev.position().toPoint()):
            self.on_tap()


class GuideLabel(QLabel):
    """The guide: flat text that says what to do next. A tap on it opens the whole plan, which the mark in its corner
    says (as on the tiles: it shows something and opens something)."""

    def __init__(self) -> None:
        super().__init__()
        self.on_tap:Callable[[], None]|None = None
        self.floor = 0 # the least height: room for GUIDE_LINES lines
        self.opens = QLabel('plan ›', self)
        self.opens.setObjectName('assist_guide_opens')
        self.opens.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    @override
    def resizeEvent(self, a0:QResizeEvent|None) -> None: # pylint: disable=invalid-name
        super().resizeEvent(a0)
        self.opens.adjustSize()
        self.opens.move(self.width() - self.opens.width() - 6, 2)

    @override
    def mouseReleaseEvent(self, ev:QMouseEvent|None) -> None: # pylint: disable=invalid-name
        super().mouseReleaseEvent(ev)
        if self.on_tap is not None and ev is not None and self.rect().contains(ev.position().toPoint()):
            self.on_tap()

    # To the layout the guide is a box of one least height that takes the room its column has left: what it says never
    # changes its size, so nothing under it moves (heightForWidth() still answers, for fit_guide())
    @override
    def hasHeightForWidth(self) -> bool: # pylint: disable=invalid-name
        return False

    @override
    def sizeHint(self) -> QSize: # pylint: disable=invalid-name
        return QSize(0, self.floor)

    @override
    def minimumSizeHint(self) -> QSize: # pylint: disable=invalid-name
        return QSize(0, self.floor)


def scrolled(text:QLabel) -> QScrollArea:
    """A text that can be longer than its dialog has room for (a plan with many actions and lessons), scrolling in place:
    the dialog keeps its size, and its buttons their place on the screen."""
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    text.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
    area.setWidget(text)
    return area


class PlanDialog(QDialog):
    """The whole plan for the bean on the roaster, as it applies to this batch: what it is, its targets, the cue of each
    phase, what was learned in earlier roasts, and everything there is to do in this roast in the order it comes up
    (the plan's actions and the background roast's cues)."""

    def __init__(self, aw:'ApplicationWindow', assist:'RoastAssist', mm:float) -> None:
        super().__init__(aw)
        self.setWindowTitle(QApplication.translate('Form Caption', 'Roast plan'))
        self.setStyleSheet(touch_style(mm))
        qmc = aw.qmc
        bean = str(qmc.beans or '').strip()
        plan = assist.plan_for(bean, assist.weight_in_g())
        parts = [bean or 'No bean set: tap BEAN']
        if plan:
            parts += describe_plan({key: value for key, value in plan.items() if key != 'lessons'})
            parts += [''] + [f"{', '.join(p for p in (lesson['roast'], lesson['date']) if p)}: {lesson['text']}" for lesson in plan.get('lessons', [])]
        elif bean:
            parts.append('No plan for this bean (plans are written in bean-plans.json in the roast folder).')
        todo = assist.todo_list(plan)
        if todo:
            parts += ['', 'In this roast, in the order it comes up:'] + [f"  {a['at']}: {a['do']} ({a.get('from', 'plan')})" for a in todo]
        text = QLabel('\n'.join(parts))
        text.setObjectName('plan_text')
        text.setTextFormat(Qt.TextFormat.PlainText) # read from files: never as markup
        text.setWordWrap(True)
        text.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        close = QPushButton(QApplication.translate('Button', 'Close'))
        close.setObjectName('plan_close')
        close.setDefault(True)
        close.clicked.connect(self.accept)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(close)
        layout = QVBoxLayout(self)
        dialog_room(layout, mm)
        layout.addWidget(scrolled(text), 1)
        layout.addLayout(buttons)
        self.resize(int(170 * mm), int(120 * mm))


class ActionsDialog(QDialog):
    """Everything that is still to do in this roast, in the order it comes up, as the list under the guide has it (who,
    what, when) but all of it: that list has room for a few rows. As it stood when it was opened."""

    def __init__(self, aw:'ApplicationWindow', assist:'RoastAssist', mm:float) -> None:
        super().__init__(aw)
        self.setWindowTitle(QApplication.translate('Form Caption', 'Still to do in this roast'))
        self.setStyleSheet(touch_style(mm))
        rows = assist.action_rows
        body = (f'<table width="100%" cellspacing="0" cellpadding="3">{assist.action_titles()}{"".join(rows)}</table>' if rows
            else 'Nothing is left to do.')
        text = QLabel(body)
        text.setObjectName('plan_text')
        text.setTextFormat(Qt.TextFormat.RichText) # made here: names and times are escaped where the rows are built
        text.setWordWrap(True)
        legend = QLabel('WHO:  A = AUTO sets it (when armed)   ·   ● = you, by hand')
        legend.setObjectName('actions_legend')
        legend.setWordWrap(True)
        close = QPushButton(QApplication.translate('Button', 'Close'))
        close.setObjectName('actions_close')
        close.setDefault(True)
        close.clicked.connect(self.accept)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(close)
        layout = QVBoxLayout(self)
        dialog_room(layout, mm)
        layout.addWidget(scrolled(text), 1)
        layout.addWidget(legend)
        layout.addLayout(buttons)
        self.resize(int(110 * mm), int(125 * mm))


class RoastAssist(QObject): # pyright: ignore[reportGeneralTypeIssues]
    """Guide, element toggles, charge preset, roast setup, weigh-out and the tasting log for the touch panel."""

    tastingAdded = pyqtSignal(object) # a tasting added from a worker thread (the agent), handled on the GUI thread

    def __init__(self, aw:'ApplicationWindow', mm:float, set_fan:Callable[[int], None]|None, set_drum:Callable[[int], None]|None,
            run_fan:Callable[[], None]|None = None, run_drum:Callable[[], None]|None = None, sections:dict[str, Any]|None = None) -> None:
        super().__init__()
        self.tastingAdded.connect(self.tasting_saved)
        self.aw = aw
        self.mm = mm
        self.set_fan = set_fan
        self.set_drum = set_drum
        self.run_fan = run_fan
        self.run_drum = run_drum
        # the panel's sections for the controls the app can set, by name ('fan', 'drum'): their set value, when they were
        # last tapped, where a cue is marked, and how AUTO sets them
        self.sections:dict[str, Any] = dict(sections or {})
        s = QSettings()
        s.beginGroup('RoastAssist')
        self.charge_et = float(s.value('chargeET', 180.0, type=float))
        self.sounds_on = bool(s.value('sounds', True, type=bool)) # what the operator has to do by hand is also heard
        self.charge_fan = int(s.value('chargeFan', 120, type=int))
        self.charge_drum = int(s.value('chargeDrum', 50, type=int))
        # what a tap on DROP sets, for the beans to leave the drum and the smoke to leave the roaster: the fan to its
        # highest speed, the drum slow
        self.drop_fan = int(s.value('dropFan', 120, type=int))
        self.drop_drum = int(s.value('dropDrum', 25, type=int))
        self.dtr_min = float(s.value('dtrMin', 20.0, type=float))
        self.dtr_max = float(s.value('dtrMax', 25.0, type=float))
        self.safe_et = float(s.value('safeET', 100.0, type=float))
        self.tare = float(s.value('tare', TARE_DEFAULT, type=float))
        # folder of past roasts to match against; defaults to the profile folder
        history_folder = str(s.value('historyFolder', '', type=str) or getattr(aw, 'userprofilepath', '') or '')
        s.endGroup()
        # roasts are saved where the roast history is read from. Artisan saves a roast by itself into the Documents
        # folder until a folder is set (Config > Autosave), and a roast saved there is no background for the next one
        # and unknown to the history: roast #162 was, while every roast before it had been put into the roast folder
        # by hand with Save As. A folder set in Config > Autosave is kept
        try:
            if history_folder and os.path.isdir(history_folder) and not QSettings().contains('autosavepath'):
                aw.qmc.autosavepath = history_folder
        except Exception as e: # pylint: disable=broad-except
            _log.debug(e)
        # the roaster is never run without all three elements on at the start: every roast starts with them on
        self.elements:list[bool] = [True] * len(ELEMENTS)
        self.start_recorded = False # element state recorded at the start of the current recording
        self.plan_noted = False # the plan the roast was roasted to is in the notes of the current recording
        self.actions_reached:dict[int, float] = {} # when each action of the plan (by its index) was first due in this roast
        self.action_shown:tuple[str, str] = ('', '') # the action the guide last showed, and whether as next or now
        self.action_flash_until = 0.0 # the guide blinks until then: an action's moment has come
        self.sounds_played:list[str] = [] # the kinds of the last sounds, newest last
        self.cue_due_at:dict[int, float] = {} # when each action of the list came due (time.monotonic())
        self.cue_sounded:dict[int, float] = {} # when the sound for each action that is the operator's was last played
        self.ready_sounded = False # 'ready to charge' was said for this preheat
        # the save at the end of a roast is said once, when it has happened: the file Artisan had open when it was
        # last looked at, and whether a recording was made since the last save
        self.saved_seen = str(getattr(aw, 'curFile', '') or '')
        self.recorded_unsaved = False
        self.manual_sounded = 0.0 # when the sound for something to do by hand was last played (time.monotonic())
        self.cue_dismissed:set[int] = set() # actions over for this roast (done, dismissed, or set otherwise): not asked for again
        self.drop_dismissed = False # the alert for the DROP aimed at was dismissed
        self.alerting:list[tuple[int, dict[str, Any]]] = [] # the actions asked for now
        self.alert_level = -1 # how hard (roast_cues.urgency); -1: nothing is asked for
        # ET while heating up, as (time.monotonic(), ET), one every two seconds: Artisan keeps only the last few
        # readings until START, too few to tell the rate it rises at
        self.preheat_readings:list[tuple[float, float]] = []
        self.drop_expected:float|None = None # roast time the DROP is expected at, from the plan or the background roast
        self.outcome_saved:tuple[str, str] = ('', '') # the roast and the outcome text last added to the plan's lessons
        self.todo:list[dict[str, Any]] = [] # the plan's actions and the background roast's cues, in the order they come up
        self.todo_key:Any = None # what self.todo was made from
        self.cues_on = bool(QSettings().value('RoastAssist/backgroundCues', True, type=bool))
        self.cue_noted:set[int] = set() # the cues whose moment passed and was looked at for the roast's notes
        self.auto_armed = False # AUTO: the app makes the fan and drum changes of the list itself; armed per roast, by a tap
        self.auto_pending:dict[int, dict[str, Any]] = {} # changes announced and not yet made, by the action's index
        self.auto_done:set[int] = set() # actions AUTO has dealt with (made, or left to the operator)
        self.guide_html = '' # the guide's text as last shown: read by the assistant's tools from their own thread
        self.guide_basis = '' # what the guide's targets are from ('plan for 1800 g', 'vs #160', ...): shown in its caption
        self.plan_cache:tuple[Any, dict[str, Any]]|None = None # the plan scaled to the batch size, and what it was scaled for
        self.cooldown_announced = False
        self.last_flagstart = False
        self.last_flagon = False
        self.lanes = ElementLanes(aw.qmc)
        self.stages = StageMarks(aw.qmc, self.lanes)

        # roast history (indexed in the background; the first scan of a large folder takes a few seconds)
        data_dir = getDataDirectory()
        cache = os.path.join(data_dir, 'roast-index.json') if data_dir else None
        self.history = RoastHistory(history_folder, cache)
        self.history.load_cache()
        threading.Thread(target=self.history.refresh, daemon=True, name='roast-history').start()
        self.tastings = TastingLog(tasting_log_path(history_folder))
        self.plans = BeanPlans(bean_plans_path(history_folder))
        threading.Thread(target=self.plans.refresh, daemon=True, name='bean-plans').start()
        self.tasting_listeners:list[Callable[[dict[str, Any]], None]] = [] # eg. the roast archive

        if len(aw.qmc.etypes) > ELEMENTS_EVENT_TYPE and aw.qmc.etypes[ELEMENTS_EVENT_TYPE] in {'Damper', ''}:
            aw.qmc.etypes[ELEMENTS_EVENT_TYPE] = 'Elements'
        # the lanes show the elements: Artisan's own drawing of these events (a step line of the number of elements on,
        # and its labels) would say the same again across the middle of the graph
        if len(aw.qmc.showEtypes) > ELEMENTS_EVENT_TYPE:
            aw.qmc.showEtypes[ELEMENTS_EVENT_TYPE] = False

        t = int(round(9 * mm)) # what the guide's text sizes are taken from: they do not grow with the buttons
        self.guide = GuideLabel()
        self.guide.on_tap = self.open_plan
        self.guide.setObjectName('assist_guide')
        self.guide.setWordWrap(True)
        # wraps within the width the panel's controls give it, never widening the panel: a wider panel narrows the graph,
        # which Artisan then redraws in full, and the guide's lines change length with every reading
        self.guide.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.guide.setTextFormat(Qt.TextFormat.RichText)
        self.guide.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.text_px = t
        guide_px = int(t * 0.38)
        # it says it is the guide, and what its targets are from: a caption in its top edge, in the guide's own colour
        # (in the first roast with a plan it was not clear where the guidance was, nor that the box of text was it)
        self.caption_px = int(t * 0.27)
        caption_h = QFontMetrics(theme_font(self.caption_px, True)).lineSpacing()
        self.caption_h = caption_h
        self.guide_caption = QLabel('GUIDE', self.guide)
        self.guide_caption.setObjectName('assist_guide_caption')
        self.guide_caption.setTextFormat(Qt.TextFormat.PlainText) # it names roasts and beans: never as markup
        self.guide_caption.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.guide_caption.move(int(round(2 * mm)), int(mm))
        # a height its text has no say in: in roast #161 the guide grew from two lines to five and back, and the preset
        # buttons under it were up to 9 mm (nearly a button's height) from where they had been at their previous tap.
        # It has room for GUIDE_LINES lines at the least, and takes what its column has left over (GuideLabel)
        font = theme_font(guide_px)
        # the time in its first line is large: the time into the phase is what the next decision is made by
        self.guide_time_px = int(t * 0.95)
        big = theme_font(self.guide_time_px, True, True)
        self.guide.floor = (caption_h + QFontMetrics(big).lineSpacing() + (GUIDE_LINES - 1) * QFontMetrics(font).lineSpacing()
            + 2 * int(mm) + 4)
        self.guide.setMinimumHeight(self.guide.floor)
        # what is to do, under the guide: one move a row, each by its one name (show_actions). Flat: it shows, it is
        # not pressed. Its words are the app's own names and escaped text of the plan, laid out as a table
        self.queue_px = int(t * 0.42)
        self.queue = TapLabel() # takes a tap: what is asked for now is dismissed
        self.queue.on_tap = self.queue_tapped
        self.action_rows:list[str] = [] # every row of what is to do, as HTML (the list itself shows the first few)
        self.queue.setObjectName('assist_queue')
        self.queue.setTextFormat(Qt.TextFormat.RichText)
        self.queue.setWordWrap(True) # the table takes the label's width, so that 'when' is at its right edge
        self.queue.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.queue.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.queue_hint_px = int(t * 0.28)
        # the rows, and the line of column titles over them
        self.queue.setFixedHeight(ACTION_ROWS * QFontMetrics(theme_font(self.queue_px, True)).lineSpacing()
            + QFontMetrics(theme_font(self.queue_hint_px, False)).lineSpacing() + 4)
        self.queue_text = ''
        self.actions_said = '' # the list in plain words, for the agent
        # AUTO: off until tapped, lit while armed, and one tap to stop (placed by the touch panel over fan and drum)
        # beside Artisan's timer, which counts up: the time left to the DROP this roast is aimed at
        self.time_left_label = QLabel('')
        self.time_left_label.setObjectName('assist_time_left')
        self.time_left_label.setTextFormat(Qt.TextFormat.PlainText)
        self.time_left_plain = '' # the time, as shown
        # what the time is counted to, in the corner over it (the row has no width to give: the legend shares it)
        self.time_left_caption = QLabel('', self.time_left_label)
        self.time_left_caption.setObjectName('assist_time_left_caption')
        self.time_left_caption.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.time_left_placed:tuple[str, int] = ('', 0) # the caption and the width it was placed for
        self.time_left_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.time_left_label.setToolTip('Time left to the DROP this roast is aimed at (the plan, else the background roast). '
            'Past it, how far past.')
        left_font = theme_font(5.6 * mm, True, True)
        self.time_left_label.setFont(left_font)
        self.time_left_label.setFixedWidth(QFontMetrics(left_font).horizontalAdvance('(−88:88)') + int(round(2 * mm))) # nothing moves
        self.time_left_over:bool|None = None
        self.auto_button = AutoButton()
        self.auto_button.setObjectName('assist_auto')
        self.auto_button.setCheckable(True)
        self.auto_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.auto_button.setToolTip(AUTO_TIP)
        self.auto_button.clicked.connect(self.toggle_auto)
        self.auto_text = ''
        self.auto_stopped_at = 0.0 # when a tap last stopped AUTO (time.monotonic())
        self.auto_fresh = False # armed since the last look at what is due
        self.auto_notice:tuple[str, float] = ('', 0.0) # what AUTO just did or why it stopped, and until when it is shown

        # the next roast mark as one large button (CHARGE, DRY END, FIRST CRACK, DROP, COOL END), placed by the touch
        # panel under the guide; it replaces Artisan's row of small mark buttons under the graph
        self.mark_lock_until = 0.0
        self.mark_done = ''
        self.mark_state:tuple[bool, ...] = ()
        # second crack is not one of the marks every roast has, so it is not a step of the mark button: a button of its
        # own over it, always there and in the same place, taking a tap from first crack to DROP
        self.second_button = QPushButton('2ND CRACK')
        self.second_button.setObjectName('assist_second')
        self.second_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.second_button.setToolTip('Mark second crack')
        self.second_button.setEnabled(False)
        self.second_button.clicked.connect(self.mark_second)
        # Undo, always in the same place beside 2ND CRACK: takes back the last mark made (a slip on DROP, a CHARGE
        # marked for a door opened). It has to be held, and says which mark it takes back
        self.undo_button = HoldButton('Undo')
        self.undo_button.setObjectName('assist_undo')
        self.undo_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.undo_button.setEnabled(False)
        self.undo_button.needs_hold = lambda: True
        self.undo_button.acted.connect(self.undo_mark)
        self.undo_button.let_go.connect(lambda: self.aw.sendmessage('Hold Undo to take the mark back'))
        self.drop_restore:dict[str, tuple[int, int]] = {} # what the fan and the drum were before a tap on DROP set them, and what it set
        self.step_button = QPushButton()
        self.step_button.setObjectName('assist_step')
        self.step_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.step_button.clicked.connect(self.mark_next)
        self.update_step_button()

        # heating elements: a row of the panel (placed by the touch panel), each button shows how long its element has
        # been on or off; the one a cue says to switch is outlined
        self.element_buttons:list[QPushButton] = []
        self.elements_bar = QFrame()
        self.elements_bar.setObjectName('assist_elements_bar')
        elements_row = QHBoxLayout(self.elements_bar)
        elements_row.setContentsMargins(0, 0, 0, 0)
        elements_row.setSpacing(int(round(1.5 * mm)))
        for i, (short, name) in enumerate(ELEMENTS):
            b = QPushButton()
            b.setObjectName(f'assist_element_{short}')
            b.setToolTip(f'{name} element: tap when you switch it on or off')
            b.setCheckable(True)
            b.setChecked(self.elements[i])
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.toggled.connect(lambda on, idx=i: self.element_toggled(idx, on))
            elements_row.addWidget(b, 1) # a third of the row each: they never move as their time text changes
            self.element_buttons.append(b)
        self.update_element_buttons()

        # the roast at a glance: bean, green weight and roasted weight tiles (tap to change), then the charge preset,
        # the tasting log and the agent; two rows, to keep the panel short enough for the screen
        actions = QGridLayout()
        self.bean_tile = Tile('assist_setup', 'BEAN', 'Roast setup: bean, green weight and background')
        self.bean_tile.clicked.connect(self.open_setup)
        self.in_tile = Tile('assist_weight_in', 'IN', 'Green weight (roast setup)')
        self.in_tile.clicked.connect(self.open_setup)
        self.out_tile = Tile('assist_weigh', 'OUT', 'Weigh out: roasted weight and weight loss')
        self.out_tile.clicked.connect(self.open_weigh_out)
        # Charge and Drop, side by side and alike: each says what it sets the fan and the drum to, a line each, and
        # has the colour its mark has on the mark button
        self.charge_button = QPushButton(f'Charge\nfan {self.charge_fan}\ndrum {self.charge_drum}')
        self.charge_button.setObjectName('assist_charge')
        self.charge_button.setToolTip(f'Set the fan to {self.charge_fan} and the drum to {self.charge_drum}, running, for the charge')
        self.charge_button.clicked.connect(self.charge_preset)
        self.drop_button = QPushButton(f'Drop\nfan {self.drop_fan}\ndrum {self.drop_drum}')
        self.drop_button.setObjectName('assist_drop')
        self.drop_button.setToolTip(f'Set the fan to {self.drop_fan} and the drum to {self.drop_drum} for the drop; after first crack it marks DROP too')
        self.drop_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.drop_button.clicked.connect(self.drop_tapped)
        self.tasting_button = QPushButton('Tasting\nlog')
        self.tasting_button.setObjectName('assist_tasting')
        self.tasting_button.clicked.connect(self.open_tasting)
        for b in (self.charge_button, self.tasting_button):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        for b in (self.charge_button, self.drop_button): # their text does not widen their column: the four stay equal
            b.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        # the tiles share the row by what each has to show (a bean's name, a weight with its unit), not by the four
        # columns of the buttons under them: with Charge and Drop a column each, a quarter is too narrow for '1200 g'
        tiles = QHBoxLayout()
        for tile, share in ((self.bean_tile, 19), (self.in_tile, 10), (self.out_tile, 10)):
            tile.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            tiles.addWidget(tile, share)
        actions.addLayout(tiles, 0, 0, 1, 4)
        actions.addWidget(self.charge_button, 1, 0)
        actions.addWidget(self.drop_button, 1, 1)
        actions.addWidget(self.tasting_button, 1, 2)
        for column in range(4):
            actions.setColumnStretch(column, 1)
        self.actions = actions # the agent panel adds its button at (1, 3)

        self.box = QFrame()
        self.box.setObjectName('assist_box')
        layout = QVBoxLayout(self.box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(int(round(1.5 * mm)))
        layout.addLayout(actions)
        self.apply_styles()

    # the look of all of it (artisanlib/touch_theme.py): also called again when the window turns from dark to light
    def apply_styles(self) -> None:
        mm, h, t = self.mm, int(round(BUTTON_MM * self.mm)), self.text_px
        pad = int(round(2 * mm))
        now = f'border: 4px solid {T.ink};' # the frame of what is to be pressed now
        self.guide.setStyleSheet(f'QLabel#assist_guide {{ font-size: {int(t * 0.38)}px; color: {T.ink}; padding: {pad}px; padding-top: {self.caption_h + int(mm)}px;'
            f' padding-bottom: {int(mm)}px;'
            f' border: 1px solid {T.line}; border-radius: {CARD_RADIUS}px; background: {T.surface}; }}'
            f' QLabel#assist_guide[flash="true"] {{ background: {T.attention_fill}; border-color: {T.attention_fill}; color: {T.on_attention}; }}'
            f' QLabel#assist_guide_caption {{ font-size: {self.caption_px}px; font-weight: bold; color: {T.accent}; padding: 0px;'
            ' border: none; background: transparent; }'
            f' QLabel#assist_guide_opens {{ font-size: {int(t * 0.30)}px; color: {T.muted}; padding: 0px; border: none; background: transparent; }}'
            f' QLabel#assist_guide[flash="true"] QLabel {{ color: {T.on_attention}; }}')
        self.queue.setStyleSheet(f'QLabel#assist_queue {{ font-size: {self.queue_px}px; color: {T.ink}; background: transparent; padding: 0px {pad}px; }}')
        self.time_left_caption.setStyleSheet(f"QLabel#assist_time_left_caption {{ font-family: '{SANS}'; font-size: {int(round(2.3 * mm))}px;"
            f' font-weight: normal; color: {T.muted}; background: transparent; }}')
        self.time_left_over = None # its colour is set with the next refresh
        self.auto_button.setStyleSheet(raised('QPushButton#assist_auto')
            + filled('QPushButton#assist_auto:checked', T.attention_fill)
            # a change is announced: white, so that 'about to act' does not look like 'armed'
            + ' QPushButton#assist_auto[announcing="true"]:checked { background: #ffffff; color: #1b1206; border-color: #ffffff; }'
            + f' QPushButton#assist_auto {{ min-height: {h}px; max-height: {h}px; font-size: {int(h * 0.29)}px; padding: 0px; }}'
            ' QPushButton#assist_auto:checked { font-weight: bold; }')
        self.second_button.setStyleSheet(filled('QPushButton#assist_second', SECOND_COLOR) + resting('QPushButton#assist_second:disabled')
            + f' QPushButton#assist_second {{ min-height: {int(h * 0.8)}px; max-height: {int(h * 0.8)}px; font-size: {int(h * 0.32)}px;'
            f" font-family: '{CONDENSED}'; font-weight: bold; border-radius: {RADIUS}px; }}")
        self.undo_button.setStyleSheet(raised('QPushButton#assist_undo') + resting('QPushButton#assist_undo:disabled')
            + f' QPushButton#assist_undo {{ min-height: {int(h * 0.8)}px; max-height: {int(h * 0.8)}px; font-size: {int(h * 0.25)}px;'
            f" font-family: '{CONDENSED}'; font-weight: bold; }}")
        tall = int(h * 1.5)
        self.step_button.setStyleSheet(raised('QPushButton#assist_step') + resting('QPushButton#assist_step:disabled')
            + ''.join(filled(f'QPushButton#assist_step[mark="{label}"]', color) for _, label, _, _, color in MARK_STEPS)
            + f' QPushButton#assist_step {{ min-height: {tall}px; max-height: {tall}px; font-size: {int(h * 0.46)}px;'
            f" font-family: '{CONDENSED}'; font-weight: bold; }}"
            f' QPushButton#assist_step[mark="CHARGE"] {{ font-size: {int(h * 0.40)}px; }}' # its second line is the longest
            f' QPushButton#assist_step[cue="now"] {{ {now} min-height: {tall - 6}px; max-height: {tall - 6}px; }}')
        self.elements_bar.setStyleSheet(raised() + filled('QPushButton:checked', T.heat)
            + f" QPushButton {{ min-height: {h}px; max-height: {h}px; font-size: {int(h * 0.32)}px; font-family: '{CONDENSED}'; font-weight: bold; }}"
            f' QPushButton[cue="next"] {{ border: 2px dashed {T.accent}; min-height: {h - 2}px; max-height: {h - 2}px; }}'
            f' QPushButton[cue="now"] {{ {now} min-height: {h - 6}px; max-height: {h - 6}px; }}'
            ' QFrame#assist_elements_bar { background: transparent; }')
        self.box.setStyleSheet(raised()
            + filled('QPushButton#assist_charge', MARK_STEPS[0][4]) + filled('QPushButton#assist_drop', MARK_STEPS[3][4])
            + resting('QPushButton#assist_charge:disabled') + resting('QPushButton#assist_drop:disabled')
            + f' QPushButton {{ min-height: {h}px; border-radius: {RADIUS}px; }}'
            ' QPushButton#assist_charge, QPushButton#assist_drop, QPushButton#assist_tasting, QPushButton#assist_agent {'
            f" font-family: '{CONDENSED}'; font-weight: bold; font-size: {int(h * 0.30)}px; padding: 0px; }}"
            f' QPushButton#assist_charge, QPushButton#assist_drop {{ font-size: {int(h * 0.265)}px; }}'
            ' QFrame#assist_box, QLabel { background: transparent; }'
            f' QLabel[objectName$="_caption"] {{ font-size: {int(t * 0.27)}px; color: {T.muted}; }}'
            f" QLabel[objectName$=\"_value\"] {{ font-size: {int(t * 0.50)}px; font-family: '{CONDENSED}'; font-weight: bold; color: {T.ink}; }}"
            f' QLabel[objectName$="_opens"] {{ font-size: {int(t * 0.30)}px; color: {T.muted}; }}'
            f' QPushButton#assist_setup, QPushButton#assist_weight_in, QPushButton#assist_weigh {{ min-height: {h - 2}px; border-width: 2px; }}'
            f' QPushButton[attention="true"] {{ border: 2px solid {T.attention}; }}'
            f' QPushButton[attention="true"] QLabel[objectName$="_value"] {{ color: {T.attention}; }}')

    # ---- elements

    def element_state_text(self) -> str:
        return state_text(self.elements)

    def element_toggled(self, idx:int, on:bool) -> None:
        self.elements[idx] = on
        name = ELEMENTS[idx][1]
        self.record_elements(f"{name} {'on' if on else 'off'} ({self.element_state_text()})")
        self.update_element_buttons()
        self.aw.sendmessage(f"{name} element {'on' if on else 'off'}")

    def set_elements(self, state:list[bool]) -> None:
        self.elements = list(state)
        for b, on in zip(self.element_buttons, self.elements, strict=True):
            if b.isChecked() != on:
                b.blockSignals(True)
                b.setChecked(on)
                b.blockSignals(False)
        self.update_element_buttons()

    # 'Left / on 3:12': how long each element has been in its state, from the logged events while recording
    def update_element_buttons(self) -> None:
        qmc = self.aw.qmc
        periods = self.lanes.periods() if qmc.flagstart and qmc.timex else [[] for _ in ELEMENTS]
        now = qmc.timex[-1] if qmc.timex else 0.0
        for (_, name), b, on, ps in zip(ELEMENTS, self.element_buttons, self.elements, periods, strict=True):
            since = None
            if ps:
                start, end = ps[-1]
                since = start if on and end is None else (end if not on else None)
            state = 'on' if on else 'off'
            text = f'{name}\n{state} {mmss(now - since)}' if since is not None else f'{name}\n{state}'
            if b.text() != text:
                b.setText(text)

    def record_elements(self, description:str) -> None:
        qmc = self.aw.qmc
        if not qmc.flagstart or not qmc.timex:
            return # recorded with the first reading of the recording
        try:
            value = 10 * sum(self.elements) # 0..30 on the event scale: the number of elements on
            qmc.EventRecordAction(extraevent=1, eventtype=ELEMENTS_EVENT_TYPE,
                eventvalue=qmc.eventsExternal2InternalValue(value), eventdescription=description)
            self.lanes.update()
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)

    # ---- charge preset

    # fan and drum to their charge speeds, and running: in the first roast on 5.0.1 the button set the speeds of two
    # stopped drives, which stayed stopped
    def charge_preset(self) -> None:
        for run, set_speed, speed in ((self.run_fan, self.set_fan, self.charge_fan), (self.run_drum, self.set_drum, self.charge_drum)):
            if run is not None:
                run()
            if set_speed is not None:
                set_speed(speed)

    # ---- the next roast mark

    def marked(self, slot:int) -> bool:
        ti = self.aw.qmc.timeindex
        return ti[0] > -1 if slot == 0 else ti[slot] > 0

    # the step after the last one made: a skipped mark (no DRY END before FIRST CRACK) is not offered afterwards
    def next_step(self) -> tuple[int, str, str, str, str]|None:
        last = -1
        for i, step in enumerate(MARK_STEPS):
            if self.marked(step[0]):
                last = i
        return MARK_STEPS[last + 1] if last + 1 < len(MARK_STEPS) else None

    def mark_next(self) -> None:
        qmc = self.aw.qmc
        # a mark made since the last refresh (CHARGE or DROP detected automatically a moment ago) locks the button
        # now: the tap was meant for the mark the button showed, never for the one after it
        shown = self.step_button.property('mark')
        self.update_step_button()
        step = self.next_step()
        if step is None or not qmc.flagstart or time.monotonic() < self.mark_lock_until or step[1] != shown:
            return
        try:
            getattr(qmc, step[3])() # Artisan's own mark function, as its mark button calls it
            if step[1] == 'DROP' and self.marked(step[0]):
                self.drop_preset()
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
        self.update_step_button()

    # The last mark made in this recording, of all six (2ND CRACK too): (timeindex slot, name, Artisan's mark function)
    def last_mark(self) -> tuple[int, str, str]|None:
        qmc = self.aw.qmc
        if not qmc.flagstart:
            return None
        made = [(qmc.timeindex[slot], slot, name, function) for slot, name, function in UNDO_MARKS if self.marked(slot)]
        if not made:
            return None
        _, slot, name, function = max(made)
        return slot, name, function

    # Undo (held): the last mark is taken back, by Artisan's own means (its mark function, called for a mark that is
    # made, takes it back). After a DROP that was tapped, the fan and the drum go back to what they were, unless they
    # were set to something else since. A CHARGE or DROP taken back is not marked automatically again in this
    # recording: the mark button marks it
    def undo_mark(self) -> None:
        qmc = self.aw.qmc
        last = self.last_mark()
        if last is None:
            return
        slot, name, function = last
        try:
            getattr(qmc, function)()
            if self.marked(slot):
                self.aw.sendmessage(f'{name} could not be taken back')
                return
            if slot == 6:
                for control, (before, set_to) in self.drop_restore.items():
                    section = self.sections.get(control)
                    if section is not None and section.setpoint() == set_to and before != set_to:
                        section.set_now(before)
                self.drop_restore = {}
            self.add_note(f'[undo] {name} taken back')
            self.aw.sendmessage(f'Undone: {name}' + (' · mark it with the large button when it happens' if slot in {0, 6} else ''))
            self.mark_done = ''
            self.mark_lock_until = time.monotonic() + 1.5 # the finger is still near: no mark right away
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
        self.update_step_button()

    # A tap on DROP also sets the roaster for it: the fan to its drop speed, the drum to its. Only the tap does: a
    # DROP that Artisan detects from the falling bean temperature is a mark and nothing more, as the operator was at
    # the door then and not at the screen. The speeds of drives that run are set; a stopped drive stays stopped
    def drop_preset(self) -> None:
        self.drop_restore = {name: (self.sections[name].setpoint(), speed) for name, speed in (('fan', self.drop_fan), ('drum', self.drop_drum))
            if name in self.sections}
        for set_speed, speed in ((self.set_fan, self.drop_fan), (self.set_drum, self.drop_drum)):
            if set_speed is not None:
                set_speed(speed)
        self.aw.sendmessage(f'DROP: fan {self.drop_fan}, drum {self.drop_drum}')

    # The Drop button beside Charge: the same as a tap on DROP on the mark button once that is the next mark (after
    # first crack): the mark, and the fan and the drum for the drop. Before that it only sets the two, as Charge
    # does: a tap by mistake early in a roast marks nothing, and Artisan marks a DROP it sees by itself
    def drop_tapped(self) -> None:
        qmc = self.aw.qmc
        step = self.next_step()
        try:
            if qmc.flagstart and step is not None and step[1] == 'DROP' and time.monotonic() >= self.mark_lock_until:
                qmc.markDrop()
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
        self.drop_preset()
        self.update_step_button()

    def mark_second(self) -> None:
        qmc = self.aw.qmc
        if not (qmc.flagstart and self.marked(2) and not self.marked(4) and not self.marked(6)):
            return # Artisan's function takes a second call as 'undo': the button marks once
        try:
            qmc.mark2Cstart()
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
        self.update_step_button()

    def update_step_button(self) -> None:
        qmc = self.aw.qmc
        state = tuple(self.marked(s[0]) for s in MARK_STEPS) if qmc.flagstart else ()
        if state != self.mark_state:
            # a new mark, by a tap or detected automatically: shown as done for a moment, without taking a tap
            new = [s for s, was, now in zip(MARK_STEPS, self.mark_state or (False,) * len(MARK_STEPS), state, strict=False) if now and not was]
            if new and self.mark_state:
                slot, label = new[-1][0], new[-1][1]
                at = self.mark_time(slot) if slot else 0.0
                self.mark_done = f'✓ {label}' + (f' {mmss(at)}' if slot else '')
                self.mark_lock_until = time.monotonic() + MARK_LOCK_S
            self.mark_state = state
        step = self.next_step()
        locked = time.monotonic() < self.mark_lock_until
        if not qmc.flagstart:
            text, mark, enabled = 'CHARGE\nafter START', '', False
        elif step is None:
            text, mark, enabled = f'{self.mark_done or "✓ COOL END"}\nall marks made', '', False
        elif locked:
            text, mark, enabled = (f'{self.mark_done}\nnext: {step[1]}' if self.mark_done else f'{step[1]}\nin a moment'), '', False
        else:
            does = f'fan {self.drop_fan} · drum {self.drop_drum}' if step[1] == 'DROP' else step[2] # what the tap sets
            text, mark, enabled = f'{step[1]}\n{does}', step[1], True
        second_at = self.mark_time(4) if qmc.flagstart and self.marked(4) else None
        second = f'✓ 2ND CRACK {mmss(second_at)}' if second_at is not None else '2ND CRACK'
        if self.second_button.text() != second:
            self.second_button.setText(second)
        second_on = bool(qmc.flagstart) and self.marked(2) and not self.marked(4) and not self.marked(6)
        last = self.last_mark()
        undo = f'Undo\n{last[1]}' if last is not None else 'Undo'
        if self.undo_button.text() != undo:
            self.undo_button.setText(undo)
        if self.undo_button.isEnabled() != (last is not None):
            self.undo_button.setEnabled(last is not None)
        # Charge sets the roaster for beans going in, Drop for beans coming out: each takes a tap only when that can
        # be meant. With beans in the drum a slip on Charge (beside Tasting log) set the fan to 120 and the drum to 50
        in_drum = bool(qmc.flagstart) and self.marked(0) and not self.marked(6)
        for b, on in ((getattr(self, 'charge_button', None), not in_drum), (getattr(self, 'drop_button', None), in_drum)):
            if b is not None and b.isEnabled() != on: # not there yet while the panel is being built
                b.setEnabled(on)
        if self.second_button.isEnabled() != second_on:
            self.second_button.setEnabled(second_on)
        if self.step_button.text() != text:
            self.step_button.setText(text)
        self.step_button.setToolTip(f'Mark {step[1]}' if step is not None else 'All roast marks made') # names the tap in the interaction log
        if self.step_button.isEnabled() != enabled:
            self.step_button.setEnabled(enabled)
        if self.step_button.property('mark') != mark:
            self.step_button.setProperty('mark', mark)
            style = self.step_button.style()
            if style is not None:
                style.unpolish(self.step_button)
                style.polish(self.step_button)

    # ---- readings

    def readings(self) -> tuple[float|None, float|None, float|None]:
        qmc = self.aw.qmc
        if qmc.flagstart:
            return last_value(qmc.temp1), last_value(qmc.temp2), last_value(qmc.delta2)
        if qmc.flagon:
            return last_value(qmc.on_temp1), last_value(qmc.on_temp2), last_value(getattr(qmc, 'on_delta2', []))
        return None, None, None

    def roast_time(self) -> float|None:
        qmc = self.aw.qmc
        try:
            if qmc.flagstart and qmc.timeindex[0] > -1 and qmc.timex:
                end = qmc.timex[qmc.timeindex[6]] if qmc.timeindex[6] > 0 else qmc.timeclock.elapsedMilli()
                return end - qmc.timex[qmc.timeindex[0]]
        except Exception: # pylint: disable=broad-except
            pass
        return None

    def mark_time(self, i:int) -> float|None:
        qmc = self.aw.qmc
        try:
            if qmc.timeindex[0] > -1 and qmc.timeindex[i] > 0:
                return qmc.timex[qmc.timeindex[i]] - qmc.timex[qmc.timeindex[0]]
        except Exception: # pylint: disable=broad-except
            pass
        return None

    def weight_in_g(self) -> float:
        return self.weight_g(0)

    def weight_out_g(self) -> float:
        return self.weight_g(1)

    def weight_g(self, i:int) -> float:
        try:
            w = self.aw.qmc.weight
            return float(w[i] or 0) * grams_per_unit(w[2])
        except Exception: # pylint: disable=broad-except
            return 0.0

    # BT of the loaded background roast at the given time after its CHARGE
    def background_bt(self, t:float) -> float|None:
        qmc = self.aw.qmc
        try:
            if qmc.timeindexB[0] < 0 or not qmc.timeB:
                return None
            target = qmc.timeB[qmc.timeindexB[0]] + t
            i = bisect.bisect_left(qmc.timeB, target)
            if 0 < i < len(qmc.timeB) and qmc.temp2B[i] != -1:
                return float(qmc.temp2B[i])
        except Exception: # pylint: disable=broad-except
            pass
        return None

    def background_entry(self) -> dict[str, Any]|None:
        path = str(getattr(self.aw.qmc, 'backgroundpath', '') or '')
        if not path or not getattr(self.aw.qmc, 'background', False):
            return None
        norm = os.path.normcase(os.path.normpath(path))
        for r in self.history.roasts():
            if os.path.normcase(os.path.normpath(r['path'])) == norm:
                return r
        return None

    # ---- guide

    # The moment a recording is saved (Artisan saves it by itself, some seconds after OFF or with the weigh-out), it is
    # said: a sound of its own, the message line, the guide blinking, and the list of roasts to follow read again, so
    # that the roast just made is in it. After roast #164 the save was missed, and the roast could not be chosen as
    # the one to follow: the list was only read when the app started
    def note_save(self) -> None:
        aw = self.aw
        path = str(getattr(aw, 'curFile', '') or '')
        if path == self.saved_seen or aw.qmc.flagstart:
            return
        self.saved_seen = path
        if not path or not self.recorded_unsaved or aw.qmc.safesaveflag:
            return
        self.recorded_unsaved = False
        self.action_flash_until = time.monotonic() + 6
        self.sound('saved')
        aw.sendmessage(f'Roast saved: {os.path.basename(path)}')
        self.history.include(path) # wherever it was saved: it is the roast to follow next
        threading.Thread(target=self.history.refresh, daemon=True, name='roast-history').start()

    # whether the roast just made is saved (and in the roast archive): after roast #161 the File menu was opened to
    # Save As just to be sure, though it had been saved automatically. Large, and first in the guide: it is what is
    # asked at the end of a roast
    def saved_text(self) -> str:
        aw = self.aw
        path = str(getattr(aw, 'curFile', '') or '')
        large = f'font-size:{int(self.guide_time_px * 0.6)}px'
        if not path or aw.qmc.safesaveflag:
            return f'<span style="color:{T.attention};{large}"><b>NOT SAVED YET</b></span><br>File › Save'
        folder = os.path.dirname(path)
        try:
            where = 'the roast folder' if os.path.normcase(os.path.normpath(folder)) == os.path.normcase(os.path.normpath(self.history.folder)) else folder
        except Exception: # pylint: disable=broad-except
            where = folder
        text = (f'<span style="color:{T.good};{large}"><b>✓ SAVED</b></span><br><b>{html.escape(os.path.splitext(os.path.basename(path))[0])}</b>'
            f'<br>in {html.escape(where)}')
        try:
            from artisanlib import roast_archive # pylint: disable=import-outside-toplevel
            archive = roast_archive._instance # pylint: disable=protected-access
            if archive is not None:
                result = archive.last_result
                if archive.pending or archive.lock.locked() or archive.timer.isActive():
                    text += ' · archiving…'
                elif result.endswith('pushed') and 'not pushed' not in result:
                    text += f' · <span style="color:{T.good}"><b>✓ archived</b></span>'
                elif result:
                    text += f' · <span style="color:{T.attention}">archive: {html.escape(result[:60])}</span>'
        except Exception as e: # pylint: disable=broad-except
            _log.debug(e)
        return text

    # The roast level reached and the countdown to the next one, once it is less than five minutes away
    # (Config > Phases > Roast Level): 'City · City+ at 204 °C in ~0:40'.
    # With a target level (roast setup): 'City → City+ at 204 °C in ~0:40' up to it, 'City+: DROP · Full City in ~0:25'
    # within it and 'Full City: past the target City+' beyond it.
    # Empty if the indicator is off or there is nothing to say yet
    def roast_level_text(self) -> str:
        qmc = self.aw.qmc
        if not getattr(qmc, 'roastLevelFlag', False):
            return ''
        try:
            aw = self.aw
            level, _, nxt, secs = aw.roastLevelStatus()
            target = aw.roastLevelTargetIndex()
            now = f'<b>{aw.roastLevelName(level)}</b>' if level is not None else ''
            def ahead(i:int, s:float|None) -> str:
                if s is None or s > ROAST_LEVEL_ETA_SHOWN:
                    return ''
                # the limit as the BT to watch for, which it only is while BT alone makes the estimate
                bt_only = qmc.roastLevelETweight == 0 and qmc.roastLevelXweight == 0
                at = f' at {qmc.roastLevelLimits[i] - qmc.roastLevelOffset:.0f} °{qmc.mode}' if bt_only else ''
                style = f'color:{T.attention}' if s <= ROAST_LEVEL_ETA_WARN else ''
                return f'{aw.roastLevelName(i)}{at} in <span style="{style}"><b>~{mmss(s)}</b></span>'
            if target is not None and nxt is not None and (level is None or level < target):
                to_target = ahead(target, aw.roastLevelSeconds(target))
                if not to_target:
                    return now
                return f'{now} → {to_target}' if now else f'Target {to_target}'
            if target is not None and level == target and qmc.timeindex[6] <= 0:
                after = ahead(nxt, secs) if nxt is not None else ''
                return f'<span style="color:{T.good}"><b>{aw.roastLevelName(level)}: DROP</b></span>' + (f' · {after}' if after else '')
            if target is not None and level is not None and level > target:
                return f'<span style="color:{T.attention}">{now}: past the target {aw.roastLevelName(target)}</span>'
            return ' · '.join(p for p in (now, ahead(nxt, secs) if nxt is not None else '') if p)
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
            return ''

    def refresh(self) -> None:
        qmc = self.aw.qmc
        if qmc.flagon != self.last_flagon:
            self.last_flagon = qmc.flagon
            if qmc.flagon: # a new roast session: the elements are all switched on to preheat
                self.set_elements([True] * len(ELEMENTS))
            else: # the roast is over: what came of it goes to the plan's lessons, weighed or not
                self.record_outcome()
        if qmc.flagstart != self.last_flagstart:
            self.last_flagstart = qmc.flagstart
            self.start_recorded = False
            self.plan_noted = False
            self.cooldown_announced = False
            if qmc.flagstart:
                self.recorded_unsaved = True
                self.actions_reached = {}
                self.action_shown = ('', '')
                self.outcome_saved = ('', '')
                self.cue_noted = set()
                self.cue_due_at, self.cue_sounded, self.cue_dismissed, self.drop_dismissed = {}, {}, set(), False
                self.auto_done = set()
            self.disarm_auto() # AUTO is armed for one roast: a recording that starts or ends finds it off
            if qmc.flagstart: # every recording starts with all three on, also a second one without OFF and ON in between
                self.set_elements([True] * len(ELEMENTS))
        # the element state goes into the roast with its first reading, so that the lanes cover the whole recording
        # (a tap from then on is an event of its own)
        if qmc.flagstart and not self.start_recorded and qmc.timex:
            self.start_recorded = True
            self.record_elements(f'at start: {self.element_state_text()}')
        # at DROP, what the roast was aimed at goes into its notes: the plan may be changed for the next roast
        if qmc.flagstart and not self.plan_noted and qmc.timeindex[6] > 0:
            self.plan_noted = True
            self.note_plan()
        self.stages.check()
        self.note_save()
        self.update_element_buttons()
        self.update_step_button()
        self.refresh_tiles()
        # the guide blinks for some seconds after a roast level alert, like the badge in the top row
        flash = (time.monotonic() < max(getattr(self.aw, 'roastLevelFlashUntil', 0.), self.action_flash_until)
            and not bool(self.guide.property('flash')))
        marked = self.guide_text()
        self.guide_html = (re.sub(f'[{SPARE_FIRST}{SPARE_NEXT}{SPARE_END}]', '', marked) # all of it, for the agent
            + (f'<br>To do: {html.escape(self.actions_said)}' if self.actions_said else ''))
        # the first time of the first line (the time into the phase, the drop time after the roast) is shown large
        first, rest = (marked.split('<br>', 1) + [''])[:2] if '<br>' in marked else (marked, '')
        large = f'font-family:{CONDENSED}; font-size:{self.guide_time_px}px'
        first = re.sub(r'(\d+:\d\d)', rf'<span style="{large}"><b>\1</b></span>', first, count=1)
        text = self.fit_guide(first + ('<br>' + rest if rest else ''))
        caption = 'GUIDE' + (f' · {self.guide_basis}' if self.guide_basis else '')
        if self.guide_caption.text() != caption:
            self.guide_caption.setText(self.guide_caption.fontMetrics().elidedText(caption, Qt.TextElideMode.ElideRight,
                max(self.guide.width() - 2 * self.guide_caption.x(), 40)))
            self.guide_caption.adjustSize()
        self.show_time_left()
        if flash: # on the amber of the blink, coloured text (the countdown itself) would vanish: it goes dark
            text = re.sub('color:#[0-9a-fA-F]{6}', f'color:{T.on_attention}', text)
        self.guide.setText(text)
        if bool(self.guide.property('flash')) != flash:
            self.guide.setProperty('flash', flash)
            for w in (self.guide, self.guide_caption, self.guide.opens):
                style = w.style()
                if style is not None:
                    style.unpolish(w)
                    style.polish(w)
        try:
            self.update_cues()
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
            self.stop_auto('an error in the app') # never armed and not looking

    # beside the timer: the time left to the DROP the roast is aimed at, '(−4:12)'; orange and '(+0:20)' once past it
    def show_time_left(self) -> None:
        t = self.roast_time()
        left = self.drop_expected - t if self.drop_expected is not None and t is not None else None
        text = time_left(left)
        over = left is not None and left < 0
        if self.time_left_plain != text:
            self.time_left_plain = text
            self.time_left_label.setText(text)
        # what the time is counted to: a bare '(−9:03)' beside the timer was one more number to work out
        caption = ('past DROP' if over else 'to DROP') if text else ''
        # recording, no CHARGE yet: the timer counts since START, which is the drum warming up and no time of the roast
        # (it starts again at CHARGE). Said beside it, so that it is not read as one
        if not text and t is None and self.aw.qmc.flagstart:
            caption = 'WARM-UP · not roast time'
        if self.time_left_placed != (caption, self.time_left_label.width()):
            self.time_left_placed = (caption, self.time_left_label.width())
            self.time_left_caption.setText(caption)
            self.time_left_caption.adjustSize()
            self.time_left_caption.move(max(0, self.time_left_label.width() - self.time_left_caption.width() - 4), 0)
        if over != self.time_left_over:
            self.time_left_over = over
            self.time_left_label.setStyleSheet(f'QLabel#assist_time_left {{ color: {T.attention if over else T.muted}; }}')

    # A sound of one of the kinds of SOUNDS, played beside the app's work (the tones block for their length)
    def sound(self, kind:str) -> None:
        self.sounds_played = [*self.sounds_played[-49:], kind]
        if not self.sounds_on:
            return
        if sys.platform == 'win32':
            threading.Thread(target=play_tones, args=(SOUNDS[kind],), daemon=True, name='roast-assist-sound').start()
        else:
            QApplication.beep()

    # What is asked of the operator, by how long each thing has waited: a sound at once for something new (two at once
    # are one sound), then again and again, more often and more insistent the longer the oldest has waited, with the
    # guide blinking without a pause from the second level on. It ends when the thing is done or dismissed
    def alert(self, waiting:dict[int, float], now:float) -> None:
        if not waiting:
            self.alert_level = -1
            return
        self.alert_level = min(urgency(max(waiting.values())), len(ALERT_SOUNDS) - 1)
        every = ALERT_REPEAT_S[self.alert_level]
        new = [key for key in waiting if key not in self.cue_sounded]
        if (new and now - self.manual_sounded >= CUE_GAP_S) or now - self.manual_sounded >= every:
            self.manual_sounded = now
            for key in waiting:
                self.cue_sounded[key] = now
            self.sound(ALERT_SOUNDS[self.alert_level])
            self.action_flash_until = max(self.action_flash_until, now + (every + 1 if self.alert_level else 4))

    # A tap on the list of what is to do: what is asked for now is dismissed. It is not done, and the roast's notes
    # say so
    def dismiss_alerts(self) -> None:
        dismissed = [' + '.join(action_tags(action)) for _, action in self.alerting]
        for i, action in self.alerting:
            self.cue_dismissed.add(i)
            if action.get('builtin'): # the cooling fan: the tap is how the app is told that it is on
                self.add_note(f"[cue] acknowledged: {str(action['do']).capitalize()}")
            else:
                self.add_note(f"[cue] dismissed, not done: {action['do']} ({action.get('from', 'plan')}, {action['at']})")
        if self.alert_level >= 0 and DROP_ALERT in self.cue_sounded and not self.drop_dismissed and self.drop_expected is not None:
            t = self.roast_time()
            if t is not None and t >= self.drop_expected:
                self.drop_dismissed = True
                dismissed.append('DROP')
        if dismissed:
            self.alerting = []
            self.action_flash_until = 0.0
            self.aw.sendmessage(f"Dismissed: {', '.join(dismissed)}")
            self.update_cues()

    # the mark button framed in white while it is time to make its mark ('Drop now')
    def set_step_cue(self, on:bool) -> None:
        cue = 'now' if on else ''
        if (self.step_button.property('cue') or '') != cue:
            self.step_button.setProperty('cue', cue)
            style = self.step_button.style()
            if style is not None:
                style.unpolish(self.step_button)
                style.polish(self.step_button)

    # The guide's text as it fits the guide's fixed height: all of it if it fits, else without what guide_text() marked
    # as spare, in two steps. Measured on the label itself, at the width it has
    def fit_guide(self, marked:str) -> str:
        every = f'[{SPARE_FIRST}{SPARE_NEXT}{SPARE_END}]'
        text = re.sub(every, '', marked)
        if SPARE_END not in marked or self.guide.width() < 50:
            return text
        for spare in ('', SPARE_FIRST, f'{SPARE_FIRST}{SPARE_NEXT}'):
            text = re.sub(every, '', re.sub(f'[{spare}][^{SPARE_END}]*{SPARE_END}', '', marked) if spare else marked)
            self.guide.setText(text)
            if self.guide.heightForWidth(self.guide.width()) <= self.guide.height():
                break
        return text

    # What the plan says to do now or next, as the guide's second line ('' without a plan's actions): 'NOW: Right
    # element off' in orange for a while from the moment an action is due (the guide blinks and Artisan's message line
    # says it too), else 'Next: Right element off at BT 175 · in ~0:45'
    def action_line(self, plan:dict[str, Any], t:float, bt:float|None, et:float|None, ror:float|None, dry:float|None, fcs:float|None) -> str:
        actions = self.todo_list(plan)
        if not actions:
            return ''
        state = next_action(actions, t, bt, et, ror, {'dry': dry, 'fcs': fcs}, self.actions_reached, self.is_settled)
        if state is None:
            return ''
        status, action, _ = state
        if status == 'now' and self.action_shown != (action['do'], 'now'):
            self.action_flash_until = time.monotonic() + 8
            self.aw.sendmessage(f"NOW: {' + '.join(action_tags(action))} ({action.get('from', 'plan')}, {action['at']})")
        self.action_shown = (action['do'], 'now' if status == 'now' else 'next')
        return ''

    # The plan's actions and the background roast's cues as one list (artisanlib/roast_cues.py), made anew when the
    # plan's actions or the background roast change. A list that changes during a roast starts over: what was due
    # before is due again if it is not so yet
    def todo_list(self, plan:dict[str, Any]) -> list[dict[str, Any]]:
        qmc = self.aw.qmc
        actions = plan.get('actions', [])
        has_bg = bool(getattr(qmc, 'background', False)) and self.cues_on and len(qmc.timeB) > 2 and qmc.timeindexB[0] > -1
        key = (tuple((a['at'], a['do']) for a in actions), str(qmc.backgroundpath) if has_bg else '', len(qmc.backgroundEvents) if has_bg else 0)
        if key != self.todo_key:
            cues:list[dict[str, Any]] = []
            if has_bg:
                bg = self.background_entry()
                origin = f"#{bg['name'].split(' ')[0]}" if bg is not None else 'background'
                cues = background_cues(qmc.timeB, qmc.temp2B, qmc.timeindexB, qmc.backgroundEvents, qmc.backgroundEtypes, qmc.backgroundEvalues,
                    qmc.backgroundEStrings, {section.n: name for name, section in self.sections.items()}, ELEMENTS_EVENT_TYPE, origin)
            times = [time_on(a, qmc.timeB, qmc.temp2B, qmc.timeindexB) if has_bg else None for a in actions]
            self.todo = merged_actions(actions, cues, times)
            if self.todo_key is not None:
                self.actions_reached, self.cue_noted, self.auto_done, self.auto_pending = {}, set(), set(), {}
                self.cue_due_at, self.cue_sounded, self.cue_dismissed = {}, {}, set()
                if self.auto_armed and qmc.flagstart: # the list starts over: what is past would be due again, and made
                    self.stop_auto('the plan or the background roast changed')
            self.todo_key = key
        return self.todo

    def setpoints(self) -> dict[str, int|None]:
        return {name: section.setpoint() for name, section in self.sections.items()}

    # whether what an action says is already so: the fan and the drum at its values, the elements as it switches them
    def is_settled(self, action:dict[str, Any]) -> bool:
        return cue_settled(action, self.setpoints(), dict(zip(ELEMENT_NAMES, self.elements, strict=True)))

    def add_note(self, text:str) -> None:
        qmc = self.aw.qmc
        notes = str(qmc.roastingnotes or '')
        qmc.roastingnotes = (notes + '\n' if notes else '') + text
        qmc.fileDirtySignal.emit()

    # ---- AUTO: the app makes the list's fan and drum changes itself

    def toggle_auto(self, checked:bool = False) -> None:
        qmc = self.aw.qmc
        if checked and not (qmc.flagon and qmc.flagstart and qmc.timeindex[6] <= 0):
            # it is armed for the roast being recorded (a recording that starts finds it off)
            self.aw.sendmessage('AUTO is armed during a roast: press START first')
            checked = False
        elif checked and time.monotonic() - self.auto_stopped_at < AUTO_REARM_S:
            # the second tap of a hurried or bounced double tap: the first one stopped it, and stopped it stays
            self.aw.sendmessage('AUTO is off. Tap again to arm it')
            checked = False
        elif checked and any(section.problem for section in self.sections.values()):
            self.aw.sendmessage('AUTO is not armed: the last fan or drum command was not confirmed')
            checked = False
        was_armed = self.auto_armed
        self.auto_armed = bool(checked)
        if not self.auto_armed:
            if was_armed:
                self.auto_stopped_at = time.monotonic()
            if self.auto_pending:
                self.aw.sendmessage('AUTO stopped: nothing was changed')
            self.auto_done |= set(self.auto_pending) # what was announced is not announced again
            self.auto_pending = {}
        else:
            self.auto_fresh = True
            self.auto_notice = ('', 0.0)
            self.aw.sendmessage('AUTO armed: fan and drum follow the plan and the background roast until DROP. Tap AUTO to stop')
        self.show_auto()

    def disarm_auto(self) -> None:
        self.auto_armed = False
        self.auto_pending = {}
        self.show_auto()

    # AUTO stops itself, and says why: on the button for a while, and in Artisan's message line
    def stop_auto(self, reason:str) -> None:
        if self.auto_armed:
            self.auto_notice = (f'AUTO STOPPED\n{reason}', time.monotonic() + AUTO_NOTICE_S)
            self.aw.sendmessage(f'AUTO stopped: {reason}')
            self.sound('stopped')
        self.disarm_auto()

    # AUTO sets values within the presets of a control (20 to 120 for the fan): a move of the background roast outside
    # them (the fan at 0 for a moment) is left to the operator
    def auto_may_set(self, name:str, value:int) -> bool:
        section = self.sections.get(name)
        presets = list(getattr(section, 'preset_buttons', {}))
        return section is not None and (not presets or min(presets) <= value <= max(presets))

    def show_auto(self, coming:str = '') -> None:
        if self.auto_button.isChecked() != self.auto_armed:
            self.auto_button.setChecked(self.auto_armed)
        notice = self.auto_notice[0] if time.monotonic() < self.auto_notice[1] else ''
        if self.auto_pending:
            # everything announced, as it will stand once made: of two changes to one control the later one
            sets:dict[str, int] = {}
            for pending in sorted(self.auto_pending.values(), key=lambda p: p['at']):
                sets.update(pending['sets'])
            left = max(0, int(round(min(p['at'] for p in self.auto_pending.values()) - time.monotonic())))
            text = f"AUTO: {describe_sets(sets, {})} in {left} s\ntap to stop"
        elif self.auto_armed:
            text = 'AUTO ARMED · tap to stop' + (f'\n{notice}' if notice else f'\nnext: {coming}' if coming else '\nnothing to set yet')
        else:
            text = notice or 'AUTO off\ntap to let fan and drum follow'
        if text != self.auto_text:
            self.auto_text = text
            self.auto_button.setText(text)
        announcing = bool(self.auto_pending)
        if bool(self.auto_button.property('announcing')) != announcing:
            self.auto_button.setProperty('announcing', announcing)
            style = self.auto_button.style()
            if style is not None:
                style.unpolish(self.auto_button)
                style.polish(self.auto_button)

    # Every refresh while a roast is recorded: where each action of the list stands, shown on the control it sets (the
    # preset or element button to tap is outlined), in the list of what comes after the guide's next action, and, with
    # AUTO armed, the fan and drum changes that are due: announced for AUTO_DELAY_S, then made. A cue whose moment
    # passed without it being done is noted with the roast
    def update_cues(self) -> None:
        qmc = self.aw.qmc
        t = self.roast_time()
        if not (qmc.flagstart and qmc.timeindex[0] > -1 and qmc.timeindex[6] <= 0 and t is not None):
            if self.auto_armed and (not qmc.flagon or qmc.timeindex[6] > 0): # DROP, or the roaster OFF: AUTO is over
                self.disarm_auto()
            if qmc.timeindex[6] > 0: # the beans are out: what was still asked for was not done
                for _, action in self.alerting:
                    if not action.get('builtin'): # the cooling fan: the app does not see whether it was switched on
                        self.add_note(f"[cue] not done: {action['do']} ({action.get('from', 'plan')}, {action['at']})")
            self.alerting, self.alert_level = [], -1
            for section in self.sections.values():
                section.set_cue(None, '', False)
            self.mark_elements({})
            self.set_step_cue(False)
            # before the beans go in, the list is the roast to come: every move, with what it waits for
            ahead:list[tuple[dict[str, Any], bool, float|None]] = [(a, False, None)
                for a in self.todo_list(self.plan_for(str(qmc.beans or '').strip(), self.weight_in_g()))]
            place = cooling_place([a for a, _, _ in ahead])
            if place is not None and self.drop_expected is not None:
                ahead.insert(place, (COOLING_ACTION, False, None))
            self.show_actions(ahead if qmc.timeindex[6] <= 0 else [])
            self.show_auto()
            return
        todo = self.todo_list(self.plan_for(str(qmc.beans or '').strip(), self.weight_in_g()))
        et, bt, ror = self.readings()
        marks = {'dry': self.mark_time(1), 'fcs': self.mark_time(2)}
        now = time.monotonic()
        open_actions:list[tuple[int, dict[str, Any], bool, float|None]] = [] # index, action, whether its moment is now, seconds until it is
        for i, action in enumerate(todo):
            if i in self.actions_reached:
                # due until it is done (the app sees the fan, the drum and the elements) or dismissed: it does not go
                # away by waiting
                if i in self.cue_dismissed:
                    continue
                if self.is_settled(action): # done (by hand or by AUTO): over for this roast, whatever is set later
                    self.cue_dismissed.add(i)
                    continue
                open_actions.append((i, action, True, 0.0))
            else:
                open_actions.append((i, action, False, due_in(action, t, bt, et, ror, marks)[1]))
        # the cooling fan, a minute before the DROP aimed at (counted from first crack once it is marked: before, the DROP
        # is an estimate that a slow roast would reach long before its beans are done)
        place = cooling_place(todo)
        if place is not None and self.drop_expected is not None and COOLING_ALERT not in self.cue_dismissed:
            start = self.drop_expected - COOLING_LEAD_S
            cooling_due = marks['fcs'] is not None and t >= start
            if cooling_due and COOLING_ALERT not in self.cue_due_at:
                self.aw.sendmessage('NOW: cooling fan on (about a minute to the drop)')
            at = next((n for n, (_, a, _, _) in enumerate(open_actions) if is_drop_action(a)), len(open_actions))
            open_actions.insert(at, (COOLING_ALERT, COOLING_ACTION, cooling_due,
                0.0 if cooling_due else (max(0.0, start - t) if marks['fcs'] is not None else None)))
        def when(action:dict[str, Any], due:bool, eta:float|None) -> str:
            return 'NOW' if due else (f'~{mmss(eta)}' if eta is not None and eta <= ACTION_ETA_SHOWN else str(action['at']))
        # on the controls: the first open action that sets each
        for name, section in self.sections.items():
            found = next(((a, due, eta) for _, a, due, eta in open_actions if name in a.get('sets', {})), None)
            if found is None:
                section.set_cue(None, '', False)
            else:
                value = int(found[0]['sets'][name])
                section.set_cue(value, f'NOW: {value}' if found[1] else f'next: {value} · {when(*found)}', found[1])
        switch = next(((a, due) for _, a, due, _ in open_actions if a.get('elements')), None)
        self.mark_elements(dict.fromkeys(switch[0]['elements'], 'now' if switch[1] else 'next') if switch is not None else {})
        # What the operator has to do by hand is asked for until it is done or dismissed, and the longer it waits the
        # harder (alert()). That is every action that is due but a fan or drum change AUTO is making: an element to
        # switch, 'Drop now', and with AUTO off the fan and the drum too. A control the operator has tapped since its
        # action came due is theirs: they chose another value, and it is not asked for again
        step = self.next_step()
        drop_now = False
        waiting:dict[int, float] = {} # how long each thing asked for has been due, by action (DROP_ALERT: the DROP aimed at)
        self.alerting = []
        for i, action, due, _ in open_actions:
            if not due:
                continue
            since = self.cue_due_at.setdefault(i, now)
            sets = action.get('sets', {})
            if not controls_of(action) and 'drop' in str(action['do']).lower() and step is not None and step[1] == 'DROP':
                drop_now = True
            if self.auto_armed and sets and not action.get('elements') and i not in self.auto_done:
                continue # AUTO's: it has a sound of its own
            if sets and not action.get('elements') and all(name in self.sections and self.sections[name].touched > since for name in sets):
                self.cue_dismissed.add(i)
                self.add_note(f"[cue] set otherwise: {action['do']} ({action.get('from', 'plan')}, {action['at']})")
                continue
            waiting[i] = now - since
            self.alerting.append((i, action))
        # the DROP the roast is aimed at (the countdown beside the timer is at zero), with or without a 'Drop now' in
        # the plan: asked for like an action, and the mark button framed until the beans are out
        if self.drop_expected is not None and t >= self.drop_expected and not self.drop_dismissed:
            if step is not None and step[1] == 'DROP':
                drop_now = True
            if DROP_ALERT not in self.cue_sounded:
                self.aw.sendmessage('Time to drop: the development aimed at is reached')
            waiting[DROP_ALERT] = t - self.drop_expected
        elif self.drop_expected is not None and self.drop_expected - t > CUE_REPEAT_S:
            self.drop_dismissed = False # first crack was marked again, later: asked for anew when it comes
            self.cue_sounded.pop(DROP_ALERT, None)
        self.alert(waiting, now)
        self.set_step_cue(drop_now)
        self.show_actions([(a, due, eta) for _, a, due, eta in open_actions])
        # AUTO
        problem = next((section.problem for section in self.sections.values() if section.problem), '')
        if self.auto_armed and problem: # a drive that does not answer: nothing more is sent to it, and nothing is noted as made
            self.stop_auto(problem)
        elif self.auto_armed and (QApplication.activeModalWidget() is not None or not self.auto_button.isVisible()):
            # a dialog is open over the panel, or the panel is hidden: AUTO can be neither seen nor stopped, so it makes
            # nothing. What was announced is announced anew, in full, once the button is back
            self.auto_pending = {}
        elif self.auto_armed:
            if self.auto_fresh: # AUTO makes what becomes due while it is armed: what was due before stays the operator's
                self.auto_fresh = False
                self.auto_done |= {i for i, action, due, _ in open_actions if due and action.get('sets')}
            for i, action, due, _ in open_actions:
                if due and action.get('sets') and i not in self.auto_done and i not in self.auto_pending:
                    sets = {name: int(value) for name, value in action['sets'].items() if self.auto_may_set(name, int(value))}
                    if len(sets) < len(action['sets']):
                        self.add_note(f"[auto] left to you: {action['do']} ({action.get('from', 'plan')}, {action['at']}): outside the presets")
                    if sets:
                        self.auto_pending[i] = {'at': now + AUTO_DELAY_S, 'started': now, 'sets': sets, 'action': action}
                        self.sound('auto') # look up: something is about to be set
                    else:
                        self.auto_done.add(i)
            for i in list(self.auto_pending):
                pending = self.auto_pending[i]
                for name in list(pending['sets']): # tapped since it was announced, or at that value already: the operator's
                    section = self.sections.get(name)
                    if section is None or section.touched > pending['started'] or section.setpoint() == pending['sets'][name]:
                        del pending['sets'][name]
                if not pending['sets']:
                    self.auto_done.add(i)
                    del self.auto_pending[i]
                elif now >= pending['at']:
                    for name, value in pending['sets'].items():
                        self.sections[name].set_now(int(value))
                    done = f"{describe_sets(pending['sets'], {})} ({pending['action'].get('from', 'plan')}, {pending['action']['at']})"
                    self.add_note(f'[auto] {done}')
                    self.aw.sendmessage(f'AUTO: {done}')
                    self.auto_notice = (f"just set: {describe_sets(pending['sets'], {})}", now + AUTO_NOTICE_S)
                    self.auto_done.add(i)
                    del self.auto_pending[i]
        coming = next((f"{describe_sets(a['sets'], {})} {when(a, due, eta)}" for i, a, due, eta in open_actions
            if a.get('sets') and i not in self.auto_done), '')
        self.show_auto(coming)

    # the element buttons a cue says to switch are outlined: dashed while it is coming, solid when it is due
    def mark_elements(self, cues:dict[str, str]) -> None:
        for name, b in zip(ELEMENT_NAMES, self.element_buttons, strict=True):
            cue = cues.get(name, '')
            if (b.property('cue') or '') != cue:
                b.setProperty('cue', cue)
                style = b.style()
                if style is not None:
                    style.unpolish(b)
                    style.polish(b)

    # What is to do, as bullets under the guide: one move a row, always in the same three places. Who makes it (● the
    # operator, a blue A where AUTO will), its name (RIGHT OFF, FAN 120, DROP: roast_cues.tags), and when, at the right
    # edge (NOW, a countdown, else what it waits for: BT 175, FC+2:30). The next action is in full colour and orange
    # when it is due; what comes after it is grey
    def show_actions(self, items:list[tuple[dict[str, Any], bool, float|None]]) -> None:
        def colored(color:str) -> str:
            return f' style="color:{color}"' if color else ''
        rows:list[str] = []
        said:list[str] = []
        for n, (action, due, eta) in enumerate(items):
            when = 'NOW' if due else (f'~{mmss(eta)}' if eta is not None and eta <= ACTION_ETA_SHOWN else when_tag(action['at']))
            names = action_tags(action)
            said.append(f"{' + '.join(names)} ({when})")
            color = T.attention if due else ('' if n == 0 else T.faint)
            when_color = T.attention if due or (eta is not None and eta <= 30) else color
            for name in names:
                control = name.split(' ')[0].lower()
                auto = (self.auto_armed and control in self.sections and control in action.get('sets', {})
                    and self.auto_may_set(control, int(action['sets'][control])))
                bullet = f'<span style="color:{T.accent}"><b>A</b></span>' if auto else '●'
                rows.append(f'<tr><td width="9%"{colored(color)}>{bullet}</td><td width="59%"{colored(color)}><b>{html.escape(name)}</b></td>'
                    f'<td width="32%" align="right"{colored(when_color)}><b>{html.escape(when)}</b></td></tr>')
        self.action_rows = list(rows) # all of them: a tap on the list shows them (open_actions)
        room = ACTION_ROWS - (1 if self.alert_level >= 0 else 0) # the last row says how to make an alert stop
        if len(rows) > room:
            more = len(rows) - (room - 1)
            rows = [*rows[:room - 1], f'<tr><td></td><td colspan="2" style="color:{T.faint}">+ {more} more · tap for all</td></tr>']
        if self.alert_level >= 0: # something is asked for: how to make it stop
            rows.append(f'<tr><td colspan="3" style="font-size:{self.queue_hint_px}px;color:{T.attention}">asked until done · tap this list to dismiss'
                + ('!' * self.alert_level) + '</td></tr>')
        text = (f'<table width="100%" cellspacing="0" cellpadding="0">{self.action_titles()}{"".join(rows)}</table>') if rows else ''
        self.actions_said = '; '.join(said)
        if text != self.queue_text:
            self.queue_text = text
            self.queue.setText(text)

    # what the three places of a row are, in small print over the list: a bare 'A' or '●' at the left edge said nothing
    # to someone who had not read about it
    def action_titles(self) -> str:
        style = f'font-size:{self.queue_hint_px}px;color:{T.faint}'
        return (f'<tr><td width="9%" style="{style}">WHO</td><td width="59%" style="{style}">WHAT</td>'
            f'<td width="32%" align="right" style="{style}">WHEN</td></tr>')

    # A tap on the list of what is to do: what is asked for now is dismissed; with nothing asked for, the whole list is
    # shown (the list under the guide has room for a few rows and says '+ 10 more')
    def queue_tapped(self) -> None:
        if self.alert_level >= 0:
            self.dismiss_alerts()
        else:
            self.open_actions()

    def open_actions(self) -> None:
        dlg = ActionsDialog(self.aw, self, self.mm)
        dlg.setObjectName('assist_actions_dialog')
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.open()

    # ---- the whole plan

    def open_plan(self) -> None:
        dlg = PlanDialog(self.aw, self, self.mm)
        dlg.setObjectName('assist_plan_dialog')
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.open()

    # What came of the roast goes into its plan's lessons, next to what the plan had: after the weigh-out (with the
    # loss) and when the roaster goes OFF (a roast not weighed). Once per roast and outcome; a second one for the same
    # roast replaces the first. The file is written off the GUI thread: the roast folder may be on a cloud drive
    def record_outcome(self) -> None:
        qmc = self.aw.qmc
        try:
            bean = str(qmc.beans or '').strip()
            drop = self.mark_time(6)
            if drop is None or self.plans.for_bean(bean) is None:
                return
            w_in, w_out = self.weight_in_g(), self.weight_out_g()
            fcs = self.mark_time(2)
            def bt_at(slot:int) -> float|None:
                i = qmc.timeindex[slot]
                return float(qmc.temp2[i]) if 0 < i < len(qmc.temp2) and qmc.temp2[i] != -1 else None
            result = {'weight_in_g': w_in, 'dry_time': self.mark_time(1), 'fcs_time': fcs, 'fcs_bt': bt_at(2), 'drop_time': drop,
                'drop_bt': bt_at(6), 'dev_time': drop - fcs if fcs is not None else None,
                'dtr_pct': 100 * (drop - fcs) / drop if fcs is not None and drop > 0 else None,
                'loss_pct': 100 * (w_in - w_out) / w_in if w_in > 0 and w_out > 0 else None}
            batch = int(getattr(qmc, 'roastbatchnr', 0) or 0)
            roast = f'#{batch}' if batch > 0 else ' '.join(str(qmc.title or '').split())[:40]
            lesson = {'date': datetime.datetime.now(datetime.UTC).astimezone().date().isoformat(), 'roast': roast,
                'text': plan_outcome(self.plan_for(bean, w_in), result), 'source': 'app'}
            if not lesson['text'] or self.outcome_saved == (roast, lesson['text']):
                return
            earlier = self.outcome_saved[0]
            self.outcome_saved = (roast, lesson['text'])
            def save() -> None: # 'earlier': the roast may have got its batch number since its first outcome
                if save_lesson(self.plans.path, bean, lesson, known_as=earlier):
                    self.plans.refresh()
            threading.Thread(target=save, daemon=True, name='bean-plan-lesson').start()
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)

    # the plan the roast was roasted to, as a line of the roast's notes ('[plan] ...'), once per roast
    def note_plan(self) -> None:
        qmc = self.aw.qmc
        try:
            plan = self.plan_for(str(qmc.beans or '').strip(), self.weight_in_g())
            line = f'[plan] {plan_note_text(plan)}' if plan else ''
            notes = str(qmc.roastingnotes or '')
            if line and line not in notes:
                qmc.roastingnotes = (notes + '\n' if notes else '') + line
                qmc.fileDirtySignal.emit()
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)

    # the plan for the bean at the batch size set, {} if there is none: its times moved to that size by what the roast
    # history says of the two sizes (kept until the bean, the weight, the plans or the history change)
    # and at the roast level chosen to drop at (the roast setup's target), if that is not the plan's own: the plan's text
    # then names the level chosen. level: the level to use in place of the target set, eg. one tapped in the dialog
    def plan_for(self, bean:str, weight_g:float, level:int|None = -1) -> dict[str, Any]:
        plan = self.plans.for_bean(bean)
        if plan is None:
            return {}
        if level == -1:
            try:
                level = self.aw.roastLevelTargetIndex()
            except Exception: # pylint: disable=broad-except
                level = None
        key = (id(plan), weight_g, len(self.history.entries), level)
        if self.plan_cache is None or self.plan_cache[0] != key:
            self.plan_cache = (key, at_level(scaled_plan(plan, weight_g, self.history.batch_size_medians), level))
        return self.plan_cache[1]

    def refresh_tiles(self) -> None:
        qmc = self.aw.qmc
        bean = str(qmc.beans or '').strip()
        bg = self.background_entry()
        self.bean_tile.show_values('BEAN' + (f" · vs #{bg['name'].split(' ')[0]}" if bg else ''), bean or 'tap to set', not bean)
        w_in, w_out = self.weight_in_g(), self.weight_out_g()
        self.in_tile.show_values('IN', f'{w_in:.0f} g' if w_in > 0 else 'set', w_in <= 0)
        dropped = qmc.timeindex[6] > 0
        loss = f' {100 * (w_in - w_out) / w_in:.1f} %' if w_in > 0 and w_out > 0 else ''
        self.out_tile.show_values('OUT' + loss, f'{w_out:.0f} g' if w_out > 0 else 'weigh', dropped and w_out <= 0)

    def guide_text(self) -> str:
        qmc = self.aw.qmc
        self.drop_expected = None
        et, bt, ror = self.readings()
        w = self.weight_in_g()
        bean = str(qmc.beans or '').strip()
        bg = self.background_entry()
        med = self.history.batch_size_medians(w) if w > 0 else {}
        plan = self.plan_for(bean, w) # empty: no plan for this bean
        same_bean = bg is not None and normalize_bean(bg['bean']) == normalize_bean(bean)
        # the guide is rich text: names that come from roast files are escaped, so they can never be read as markup
        bg_name = html.escape(f"#{bg['name'].split(' ')[0]}") if bg else ''
        med_name = f"{med.get('roasts')} roasts at {int(w)} g" if med.get('roasts') else ''
        # a target and where it is from: the plan for the bean, else the background roast, else the roasts of this
        # batch size. The plan comes first also when a roast of the bean is the background: the plan says what to aim
        # for, the roast what happened last time, and that may be what the plan was changed to avoid (roast #162, the
        # first of its bean, had a development of 1:30 where 2:15 was wanted)
        sources:list[tuple[dict[str, Any], str]] = []
        if plan:
            sources.append((plan, 'Plan'))
        if bg is not None:
            sources.append((bg, bg_name))
        sources.append((med, med_name))
        def target(key:str) -> tuple[float|None, str]:
            for source, name in sources:
                v = source.get(key)
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    return float(v), name
            return None, ''
        # what the targets are from, for the guide's caption
        if plan:
            self.guide_basis = 'plan' + (f" · times moved from {plan['scaled_from_g']:.0f} g" if 'scaled_from_g' in plan else '')
        elif bg is not None:
            self.guide_basis = f"vs #{bg['name'].split(' ')[0]}"
        else:
            self.guide_basis = f"{med.get('roasts')} roasts of this size" if med.get('roasts') else ''
        # the plan on a line, before the beans go in
        plan_note = f'<br>Plan: {html.escape(plan_summary(plan))}' if plan and plan_summary(plan) else ''
        # bean and weights are on the tiles below; the guide only says what is missing
        missing = [what for what, ok in (('bean', bool(bean)), ('green weight', w > 0)) if not ok]
        setup = f' · <span style="color:{T.attention}">set the {" and ".join(missing)}: tap BEAN</span>' if missing else ''
        bg_note = ''
        if bg is None:
            bg_note = plan_note or f'<br><span style="color:{T.attention}">No matching background: tap BEAN.</span>'
        elif plan and not same_bean and str(plan.get('reference', '')).lower() == str(bg['name']).lower():
            bg_note = plan_note # the roast the plan says to roast against, though of another bean
        elif not same_bean or (w > 0 and bg['weight_in_g'] and abs(bg['weight_in_g'] - w) > 0.1 * w):
            other = html.escape(str(bg['bean'])) if not same_bean else f'{int(bg["weight_in_g"] or 0)} g'
            bg_note = f'<br><span style="color:{T.attention}">Background {bg_name} is {other}: tap BEAN.</span>'
        else:
            bg_note = plan_note

        if not qmc.flagon:
            if qmc.timeindex[6] > 0 and qmc.timex:
                dev = self.mark_time(6)
                fc = self.mark_time(2)
                parts = [f'<b>Last roast</b>: drop {mmss(dev)}']
                if fc is not None and dev:
                    parts.append(f'development {mmss(dev - fc)} ({100 * (dev - fc) / dev:.0f} %)')
                if qmc.weight[1]:
                    parts.append(f'loss {100 * (qmc.weight[0] - qmc.weight[1]) / qmc.weight[0]:.1f} %' if qmc.weight[0] else '')
                return (f'{self.saved_text()}<br>' + ' · '.join(p for p in parts if p)
                    + f'{SPARE_FIRST}<br>To follow it in the next roast: tap <b>BEAN</b>{SPARE_END}')
            if qmc.timex and not self.recorded_unsaved and self.saved_seen and not qmc.safesaveflag:
                # a recording that ended without a DROP is kept, apart from the roasts: said, so that it is not looked for
                return f'{self.saved_text()}<br>No DROP in this recording: it is no roast, and is kept apart from the roasts{setup}'
            return f'<b>Off</b>{setup}{bg_note}'

        t = self.roast_time()
        if not qmc.flagstart or qmc.timeindex[0] < 0:
            # the roaster is charged with all three elements on: one shown off is a slip of the finger, or of the switch
            off = [name for (_, name), on in zip(ELEMENTS, self.elements, strict=True) if not on]
            if off:
                setup += (f'<br><span style="color:{T.attention}"><b>{" and ".join(off)} element{"s" if len(off) > 1 else ""} off</b>: '
                    'all three are on to charge. Switch on, then tap the button.</span>')
            if et is None:
                return f'<b>Preheat</b>{setup}'
            charge_et = float(plan['charge_et']) if 'charge_et' in plan else self.charge_et
            ready = et >= charge_et
            # how long until then, at the rate ET has risen over the last minute and a half
            moment = time.monotonic()
            if not self.preheat_readings or moment - self.preheat_readings[-1][0] >= 1.9:
                self.preheat_readings = [*self.preheat_readings[-199:], (moment, et)]
            rate, secs = time_to([at for at, _ in self.preheat_readings], [v for _, v in self.preheat_readings], charge_et)
            head = '<b>Preheat</b>'
            if ready:
                status = f'<span style="color:{T.good}"><b>Ready to charge</b></span> (ET {et:.0f} ≥ {charge_et:.0f})'
                if not self.ready_sounded: # heard once, and the guide blinks: charging is done by hand
                    self.ready_sounded = True
                    self.action_flash_until = time.monotonic() + 8
                    self.sound('ready')
                    self.aw.sendmessage(f'Ready to charge: ET {et:.0f}')
            else:
                if et < charge_et - 5: # well under it again (the heat limit cut in, the door was open): said anew when back
                    self.ready_sounded = False
                if rate is not None and secs is not None and secs <= PREHEAT_ETA_MAX_S:
                    head += f' {time_left(secs)}'
                    status = (f'to charge at ET {charge_et:.0f} · now <b>{et:.0f}</b>, '
                        f'rising {rate:.{0 if rate >= 10 else 1}f} °C/min')
                else:
                    status = (f'Charge at ET {charge_et:.0f} · now <b>{et:.0f}</b> ({charge_et - et:.0f} to go)'
                        + (f' · <span style="color:{T.attention}">not rising</span>' if rate is not None else ''))
            ce = med.get('charge_et')
            hint = f'<br>{int(w)} g roasts charged at ET {ce:.0f} (median)' if ce and w > 0 and not plan_note else ''
            return f'{head}{setup}<br>{status}{hint}{bg_note}'

        dry, fcs, drop = self.mark_time(1), self.mark_time(2), self.mark_time(6)
        self.ready_sounded = False # the beans are in: the next preheat says 'ready' again
        self.preheat_readings = []
        # the DROP this roast is aimed at, for the countdown beside the timer: the development aimed at after first
        # crack (as marked, else as aimed at), else when the background roast was dropped
        if drop is None and t is not None:
            dev_target, fc_target = target('dev_time')[0], target('fcs_time')[0]
            if dev_target and (fcs is not None or fc_target):
                self.drop_expected = (fcs if fcs is not None else fc_target or 0.0) + dev_target
            else:
                self.drop_expected = target('drop_time')[0]
        # beside each time that counts up, the time left to what it is aimed at, in brackets; orange once past it
        def left(seconds:float|None) -> str:
            if seconds is None:
                return ''
            return f' {time_left(seconds)}' if seconds >= 0 else f' <span style="color:{T.attention}">{time_left(seconds)}</span>'
        # the rate of rise and the roast time are not repeated here: they are on the ΔBT reading and the timer
        if drop is not None:
            dev = drop - fcs if fcs is not None else None
            done = f'<b>Dropped</b> {mmss(drop)}' + (f' · development {mmss(dev)} ({100 * dev / drop:.0f} %)' if dev is not None else ' · first crack not marked')
            if et is not None and et >= self.safe_et:
                cool = f'<br>Cool-down: ET <b>{et:.0f}</b> → {self.safe_et:.0f}, then OFF'
            elif et is not None:
                cool = f'<br><span style="color:{T.good}"><b>ET {et:.0f}: the roaster can go OFF</b></span>'
                if not self.cooldown_announced:
                    self.cooldown_announced = True
                    self.aw.sendmessage(f'ET below {self.safe_et:.0f} °C: the roaster can be switched off')
            else:
                cool = ''
            weigh = '' if qmc.weight[1] else '<br>Weigh out when cool: <b>OUT</b>'
            return f'{done}{cool}{weigh}'
        if fcs is not None and t is not None:
            dev = t - fcs
            dtr = 100 * dev / t if t > 0 else 0
            dtr_min, dtr_max = (plan['dtr_min'], plan['dtr_max']) if 'dtr_min' in plan else (self.dtr_min, self.dtr_max)
            lo, hi = fcs / (1 - dtr_min / 100), fcs / (1 - dtr_max / 100)
            color = T.good if dtr_min <= dtr <= dtr_max else (T.attention if dtr > dtr_max else '')
            dtr_txt = f'<span style="color:{color}"><b>{dtr:.0f} %</b></span>' if color else f'<b>{dtr:.0f} %</b>'
            refdev, dev_from = target('dev_time')
            level = self.roast_level_text()
            # the development aimed at, else the start of the drop window
            dev_left = left(refdev - dev if refdev else lo - t)
            return (f'<b>Development</b> {mmss(dev)}{dev_left}{self.action_line(plan, t, bt, et, ror, dry, fcs)}<br>'
                f'{dtr_txt} · Drop window <b>{mmss(lo)}–{mmss(hi)}</b> ({dtr_min:.0f}–{dtr_max:.0f} %)'
                + (f'{SPARE_FIRST} · {dev_from}: {mmss(refdev)}{SPARE_END}' if refdev else '') + (f'<br>{level}' if level else ''))
        if dry is not None and t is not None:
            fc_bt = target('fcs_bt')[0] or FC_BT_DEFAULT
            eta = ''
            if bt is not None and ror is not None and ror > 0.5 and fc_bt > bt:
                secs = (fc_bt - bt) / ror * 60
                style = f'color:{T.attention}' if secs <= 60 else ''
                eta = f'<br>First crack ~{fc_bt:.0f} °C in <span style="{style}"><b>~{mmss(secs)}</b></span>'
            if not eta: # first crack not marked though BT is past it: the roast level takes the line
                level = self.roast_level_text()
                eta = f'<br>{level}' if level else ''
            ref_fc, fc_from = target('fcs_time')
            # in brackets: the time left to first crack by the clock of the plan (the line under it goes by the rate of rise)
            return (f'<b>Maillard</b> {mmss(t - dry)}{left(ref_fc - t if ref_fc else None)}{self.action_line(plan, t, bt, et, ror, dry, None)}{eta}'
                + (f'{SPARE_FIRST}<br>{fc_from}: first crack at {mmss(ref_fc)}{SPARE_END}' if ref_fc else ''))
        if t is not None:
            ref_dry, dry_from = target('dry_time')
            delta = ''
            bt_bg = self.background_bt(t) if bg else None
            if bt is not None and bt_bg is not None: # on a line of its own: the first line has the two times
                delta = f'{SPARE_FIRST}<br>BT {bt - bt_bg:+.0f} vs {bg_name}{SPARE_END}'
            cue = str(plan.get('cues', {}).get('drying', ''))
            # the countdown to an action only from two minutes ahead here: with it the line takes two, as the cue does
            return (f'<b>Drying</b> {mmss(t)}{left(ref_dry - t if ref_dry else None)}'
                f'{self.action_line(plan, t, bt, et, ror, None, None)}{delta}'
                + (f'{SPARE_NEXT}<br>{dry_from}: DRY END at {mmss(ref_dry)}{SPARE_END}' if ref_dry else '')
                + SPARE_FIRST + '<br>' + (html.escape(cue) if cue else 'Tap DRY END when the beans turn yellow and smell sweet.') + SPARE_END)
        return f'<b>Recording</b>{setup}{bg_note}'

    # ---- roast setup

    def open_setup(self) -> None:
        # the folder is read again: a roast saved since the app started (the one just made, as a rule) is a roast to
        # follow in the next one. Only new and changed files are read, so this takes a moment at most
        try:
            self.history.refresh()
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
        dlg = RoastSetupDialog(self.aw, self, self.mm)
        dlg.setObjectName('assist_setup_dialog')
        dlg.open()

    # ---- weigh out

    def open_weigh_out(self) -> None:
        dlg = WeighOutDialog(self.aw, self, self.mm)
        dlg.setObjectName('assist_weigh_dialog')
        dlg.open()

    # ---- tasting log

    def open_tasting(self) -> None:
        dlg = TastingDialog(self.aw, self, self.mm)
        dlg.setObjectName('assist_tasting_dialog')
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.open()

    def relay_tasting(self, entry:dict[str, Any]) -> None:
        self.tastingAdded.emit(entry)

    def tasting_saved(self, entry:dict[str, Any]) -> None:
        for listener in self.tasting_listeners:
            try:
                listener(entry)
            except Exception as e: # pylint: disable=broad-except
                _log.exception(e)


def default_titles() -> set[str]:
    return {'', 'Roaster Scope', QApplication.translate('Scope Title', 'Roaster Scope')}


# the green weight presets: the batch sizes roasted most among the last 20 roasts (to 25 g), smallest first; roast #161
# was 875 g, which none of the fixed presets (1200-2000 g) came near
def weight_presets(roasts:list[dict[str, Any]], count:int = 4) -> list[int]:
    sizes:dict[int, int] = {}
    for r in roasts[:20]: # newest first
        w = r.get('weight_in_g')
        if isinstance(w, (int, float)) and w > 0:
            size = int(round(w / 25) * 25)
            sizes[size] = sizes.get(size, 0) + 1
    common = sorted(sizes, key=lambda s: -sizes[s])[:count]
    for w in WEIGHT_PRESETS: # filled up with the fixed presets while there are fewer sizes
        if len(common) >= count:
            break
        if all(abs(w - c) > 0.1 * w for c in common):
            common.append(w)
    return sorted(common)


def touch_style(mm:float) -> str:
    return dialog_style(int(round(9 * mm)))


class RoastSetupDialog(QDialog):
    """Name, bean, green weight and background roast, set before CHARGE."""

    def __init__(self, aw:'ApplicationWindow', assist:RoastAssist, mm:float) -> None:
        super().__init__(aw)
        self.aw = aw
        self.assist = assist
        self.setWindowTitle(QApplication.translate('Form Caption', 'Roast setup'))
        self.setStyleSheet(touch_style(mm))
        qmc = aw.qmc
        # Artisan's placeholder title ('Roaster Scope') is not a name: roast #161 was saved under it. Left empty, the
        # roast is named after the bean
        title = str(qmc.title or '').strip()
        self.name = QLineEdit('' if title in default_titles() else title)
        self.name.setPlaceholderText('the bean name')
        self.name.setObjectName('setup_name')
        self.bean = QComboBox()
        self.bean.setObjectName('setup_bean')
        self.bean.setEditable(True)
        # beans with a plan and no roast yet come first: they are the ones about to be roasted
        assist.plans.refresh()
        roasted = assist.history.beans()
        known = {normalize_bean(b) for b in roasted}
        self.bean_names = [b for b in assist.plans.beans() if normalize_bean(b) not in known] + roasted
        self.bean.addItems(self.bean_names)
        # The beans last roasted are buttons right under the field, in the dialog itself: one tap, with no list to open
        # and look through (the field's arrow still opens the whole list). Typing narrows them to the beans with those
        # letters in their name; a name that is none of them is a new bean, typed in full. Nothing completes the line
        # for the typist: a new bean that begins like an old one is not turned into the old one
        self.bean.setCompleter(None)
        self.recent_shown:list[str] = []
        self.recent_buttons:list[QPushButton] = []
        self.recent_grid = QGridLayout()
        for i in range(RECENT_BEANS):
            b = QPushButton()
            b.setObjectName(f'setup_recent_{i}')
            b.setCheckable(True)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _=False, n=i: self.pick_recent(n))
            self.recent_buttons.append(b)
            self.recent_grid.addWidget(b, i // 2, i % 2)
        self.bean.currentTextChanged.connect(lambda _: self.show_recent())
        self.bean.setCurrentText(str(qmc.beans or ''))
        self.show_recent()
        # the plan for the bean chosen, if there is one (plain text: it is read from a file)
        self.plan = QLabel()
        self.plan.setObjectName('setup_plan')
        self.plan.setTextFormat(Qt.TextFormat.PlainText)
        self.plan.setWordWrap(True)
        # a plan with many actions is taller than the dialog has room for: it scrolls, and takes no more than a share
        # of the dialog (with ten actions it had pushed Apply and Cancel under the bottom of the screen)
        self.plan_area = scrolled(self.plan)
        self.plan_area.setMaximumHeight(int(42 * mm))
        self.plan_area.setVisible(False)
        self.target_chosen = False # a target level tapped in this dialog is not replaced by a plan's
        self.weight = QLineEdit(str(int(assist.weight_in_g())) if assist.weight_in_g() else '')
        self.weight.setObjectName('setup_weight')
        self.weight.setAlignment(Qt.AlignmentFlag.AlignCenter)
        minus = QPushButton('−50')
        plus = QPushButton('+50')
        minus.clicked.connect(lambda: self.step_weight(-50))
        plus.clicked.connect(lambda: self.step_weight(50))
        wrow = QHBoxLayout()
        wrow.addWidget(minus)
        wrow.addWidget(self.weight, 1)
        wrow.addWidget(plus)
        prow = QHBoxLayout()
        for w in weight_presets(assist.history.roasts()):
            b = QPushButton(f'{w} g')
            b.setObjectName(f'setup_weight_{w}')
            b.clicked.connect(lambda _=False, v=w: self.set_weight(v))
            prow.addWidget(b)
        self.backgrounds = QListWidget()
        self.backgrounds.setObjectName('setup_backgrounds')
        self.bean.currentTextChanged.connect(lambda _: self.update_backgrounds())
        self.bean.currentTextChanged.connect(lambda _: self.update_plan())
        self.weight.textChanged.connect(lambda _: self.update_backgrounds())
        self.weight.textChanged.connect(lambda _: self.show_plan())
        # the roast level to drop at: the guide counts down to it, and an alert is given ahead of it and once it is reached
        self.targets = QButtonGroup(self)
        trow = QHBoxLayout()
        for i, text in enumerate(['None', *ROAST_LEVELS]):
            b = QPushButton(text)
            b.setObjectName('setup_target_none' if i == 0 else f'setup_target_{i - 1}')
            b.setCheckable(True)
            b.setChecked(i - 1 == (aw.roastLevelTargetIndex() if aw.roastLevelTargetIndex() is not None else -1))
            self.targets.addButton(b, i - 1)
            trow.addWidget(b)
        self.targets.buttonClicked.connect(self.target_tapped)
        apply = QPushButton(QApplication.translate('Button', 'Apply'))
        apply.setObjectName('setup_apply')
        apply.setDefault(True)
        apply.clicked.connect(self.apply)
        cancel = QPushButton(QApplication.translate('Button', 'Cancel'))
        cancel.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(cancel)
        buttons.addWidget(apply)
        layout = QVBoxLayout(self)
        dialog_room(layout, mm)
        for label, w2 in (('Roast name', self.name), ('Bean (tap one, or type)', self.bean)):
            layout.addWidget(QLabel(label))
            layout.addWidget(w2)
        layout.addLayout(self.recent_grid)
        layout.addWidget(self.plan_area)
        layout.addWidget(QLabel('Green weight (g)'))
        layout.addLayout(wrow)
        layout.addLayout(prow)
        layout.addWidget(QLabel('Drop at (target roast level)'))
        layout.addLayout(trow)
        layout.addWidget(QLabel('Background roast (same bean, closest batch size first)'))
        layout.addWidget(self.backgrounds, 1)
        layout.addLayout(buttons)
        self.resize(int(160 * mm), int(172 * mm))
        self.update_backgrounds()
        self.update_plan(opening=True)

    # the buttons under the bean field: the beans with what is typed in their name, else (nothing typed, a bean of the
    # list chosen, or no bean like it) the ones last roasted; the bean in the field is lit
    def show_recent(self) -> None:
        typed = ' '.join(self.bean.currentText().split()).lower()
        known = {' '.join(name.split()).lower() for name in self.bean_names}
        found = [name for name in self.bean_names if typed in name.lower()] if typed and typed not in known else []
        self.recent_shown = (found or self.bean_names)[:RECENT_BEANS]
        for i, b in enumerate(self.recent_buttons):
            name = self.recent_shown[i] if i < len(self.recent_shown) else ''
            b.setText(name if len(name) <= RECENT_BEAN_CHARS else name[:RECENT_BEAN_CHARS - 1] + '…')
            b.setToolTip(name)
            b.setEnabled(bool(name))
            b.setChecked(bool(name) and ' '.join(name.split()).lower() == typed)

    def pick_recent(self, n:int) -> None:
        if n < len(self.recent_shown):
            self.bean.setCurrentText(self.recent_shown[n])
        self.show_recent() # also when it was the bean in the field already: the tap had switched its light off

    def target_tapped(self, _:Any = None) -> None:
        self.target_chosen = True
        self.show_plan() # the plan's text names the level tapped

    # shows the plan for the bean chosen and takes its roast level (and, with no weight set yet, its batch size); as the
    # dialog opens, a target level set before is kept
    def update_plan(self, opening:bool = False) -> None:
        plan = self.assist.plans.for_bean(self.bean.currentText())
        if plan is not None and 'level' in plan and not self.target_chosen and not (opening and self.aw.roastLevelTargetIndex() is not None):
            button = self.targets.button(plan['level'])
            if button is not None:
                button.setChecked(True)
        if plan is not None and 'weight_g' in plan and self.weight_value() <= 0:
            self.set_weight(int(plan['weight_g']))
        self.show_plan() # after the level and weight it may have set: the text is for those

    # the plan as it applies to the weight typed: its times are moved to another batch size than it was written for
    def show_plan(self) -> None:
        targets = getattr(self, 'targets', None) # the weight field is filled before the level buttons exist
        chosen = targets.checkedId() if targets is not None else -1
        plan = self.assist.plan_for(self.bean.currentText(), self.weight_value(), chosen if chosen >= 0 else None)
        lines = [line for line in describe_plan(plan) if not line.startswith('Actions: ')] if plan else []
        if plan and plan.get('actions'): # as the list under the guide has them: a bullet a move, by its one name
            lines.append('Actions:')
            lines.extend(f"  ●  {name}   ·   {when_tag(action['at'])}" for action in plan['actions'] for name in action_tags(action))
        self.plan.setText('\n'.join(lines))
        self.plan_area.setVisible(bool(self.plan.text()))

    def set_weight(self, v:int) -> None:
        self.weight.setText(str(v)) # updates the background list through textChanged

    def step_weight(self, delta:int) -> None:
        try:
            v = int(float(self.weight.text() or 0))
        except ValueError:
            v = 0
        self.weight.setText(str(max(0, v + delta)))

    def weight_value(self) -> float:
        try:
            return float(self.weight.text().replace(',', '.'))
        except ValueError:
            return 0.0

    def update_backgrounds(self) -> None:
        self.backgrounds.clear()
        bean, w = self.bean.currentText(), self.weight_value()
        history = self.assist.history
        best = history.best_background(bean, w or None)
        rows = ([best] if best else []) + [r for r in history.by_batch_size(bean, w or None) if r is not best][:8]
        # the roast a plan says to roast against (of another bean, as a rule): first while there is none of this bean
        plan = self.assist.plans.for_bean(bean)
        reference = str(plan.get('reference', '')).lower() if plan is not None else ''
        if reference:
            ref = next((r for r in history.roasts() if str(r['name']).lower() == reference and r.get('drop_time')), None)
            if ref is not None and all(r is not ref for r in rows):
                rows.append(ref)
        for r in rows:
            fc = f"FC {mmss(r['fcs_time'])}" if r.get('fcs_time') else 'FC not marked'
            text = f"#{r['name'].split(' ')[0]} {r['bean']} · {r['date']} · {int(r['weight_in_g'] or 0)} g · {fc} · drop {mmss(r.get('drop_time'))}"
            if r is best:
                text = '★ ' + text
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, r['path'])
            self.backgrounds.addItem(item)
        none = QListWidgetItem('No background')
        none.setData(Qt.ItemDataRole.UserRole, '')
        self.backgrounds.addItem(none)
        self.backgrounds.setCurrentRow(0)

    def apply(self) -> None:
        qmc = self.aw.qmc
        try:
            qmc.title = self.name.text().strip() or self.bean.currentText().strip() or qmc.title
            self.aw.setTitleSignal.emit(qmc.title, False) # the title over the graph
            qmc.beans = self.bean.currentText().strip()
            w = self.weight_value()
            if w > 0:
                factor = grams_per_unit(qmc.weight[2])
                qmc.weight = (round(w / factor, 3), qmc.weight[1], qmc.weight[2]) # the weight is an immutable tuple
            item = self.backgrounds.currentItem()
            path = str(item.data(Qt.ItemDataRole.UserRole)) if item is not None else ''
            if path:
                self.aw.loadbackgroundRedraw(path, True, True) # chosen explicitly: shown even if backgrounds are hidden on loading a profile
            elif item is not None:
                self.aw.deleteBackground()
                qmc.redraw(recomputeAllDeltas=False)
            qmc.roastLevelTarget = self.targets.checkedId()
            self.aw.updateRoastLevel()
            qmc.fileDirtySignal.emit()
            target = self.aw.roastLevelTargetIndex()
            self.aw.sendmessage(f'Roast setup: {qmc.beans}, {int(w)} g' + (f', background {os.path.basename(path)}' if path else '')
                + (f', drop at {self.aw.roastLevelName(target)}' if target is not None else ''))
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
        self.accept()


class WeighOutDialog(QDialog):
    """Roasted weight from the scale reading minus the stored weight of the cooling container."""

    def __init__(self, aw:'ApplicationWindow', assist:RoastAssist, mm:float) -> None:
        super().__init__(aw)
        self.aw = aw
        self.assist = assist
        self.setWindowTitle(QApplication.translate('Form Caption', 'Weigh out'))
        self.setStyleSheet(touch_style(mm))
        self.reading = QLineEdit()
        self.reading.setObjectName('weigh_reading')
        self.reading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.reading.setPlaceholderText('scale reading in g')
        self.tare = QLineEdit(f'{assist.tare:g}')
        self.tare.setObjectName('weigh_tare')
        self.tare.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.result_label = QLabel()
        self.result_label.setObjectName('weigh_result')
        self.result_label.setWordWrap(True)
        self.target:QLineEdit = self.reading
        self.reading.textChanged.connect(lambda _: self.update_result())
        self.tare.textChanged.connect(lambda _: self.update_result())
        keypad = QGridLayout()
        for i, key in enumerate(['7', '8', '9', '4', '5', '6', '1', '2', '3', '.', '0', '⌫']):
            b = QPushButton(key)
            b.setObjectName(f'weigh_key_{key}')
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _=False, k=key: self.key(k))
            keypad.addWidget(b, i // 3, i % 3)
        which = QHBoxLayout()
        for label, field in (('Scale reading', self.reading), ('Container (tare)', self.tare)):
            b = QPushButton(label)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _=False, f=field: self.select(f))
            which.addWidget(b)
        apply = QPushButton(QApplication.translate('Button', 'Apply'))
        apply.setObjectName('weigh_apply')
        apply.clicked.connect(self.apply)
        cancel = QPushButton(QApplication.translate('Button', 'Cancel'))
        cancel.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(cancel)
        buttons.addWidget(apply)
        layout = QVBoxLayout(self)
        dialog_room(layout, mm)
        w_in = assist.weight_in_g()
        layout.addWidget(QLabel(f'Green weight: {w_in:.0f} g' if w_in else 'Green weight not set (Roast setup)'))
        layout.addWidget(QLabel('Scale reading (g), cooling container included'))
        layout.addWidget(self.reading)
        layout.addWidget(QLabel('Cooling container (g), remembered'))
        layout.addWidget(self.tare)
        layout.addLayout(which)
        layout.addLayout(keypad)
        layout.addWidget(self.result_label)
        layout.addLayout(buttons)
        self.update_result()

    def select(self, field:QLineEdit) -> None:
        self.target = field
        field.setFocus()

    def key(self, k:str) -> None:
        text = self.target.text()
        if k == '⌫':
            self.target.setText(text[:-1])
        elif k != '.' or '.' not in text:
            self.target.setText(text + k)

    @staticmethod
    def number(field:QLineEdit) -> float|None:
        try:
            return float(field.text().replace(',', '.'))
        except ValueError:
            return None

    def weight_out(self) -> float|None:
        reading, tare = self.number(self.reading), self.number(self.tare) or 0.0
        if reading is None:
            return None
        return reading - tare

    def update_result(self) -> None:
        out = self.weight_out()
        w_in = self.assist.weight_in_g()
        if out is None:
            self.result_label.setText('Enter the scale reading.')
            return
        text = f'Weight out: <b>{out:.0f} g</b>'
        if w_in > 0:
            loss = 100 * (w_in - out) / w_in
            ok = 8 <= loss <= 25
            color = T.good if ok else T.bad
            text += f' · loss <span style="color:{color}"><b>{loss:.1f} %</b></span>'
            if not ok:
                text += f'<br><span style="color:{T.bad}">Outside 8–25 %: check the reading and the container weight.</span>'
        self.result_label.setText(text)

    def apply(self) -> None:
        out = self.weight_out()
        if out is None or out <= 0:
            self.result_label.setText('Enter a scale reading larger than the container weight.')
            return
        qmc = self.aw.qmc
        tare = self.number(self.tare) or 0.0
        self.assist.tare = tare
        QSettings().setValue('RoastAssist/tare', tare)
        factor = grams_per_unit(qmc.weight[2])
        qmc.weight = (qmc.weight[0], round(out / factor, 3), qmc.weight[2]) # the weight is an immutable tuple
        qmc.fileDirtySignal.emit()
        self.aw.sendmessage(f'Weight out {out:.0f} g')
        self.assist.record_outcome()
        self.accept()
