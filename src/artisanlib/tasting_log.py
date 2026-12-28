#
# ABOUT
# Tasting and grind-setting log: how each roast tasted, brewed how (method, grinder, grind setting, dose, yield,
# time), with a score and the development verdict, so that roast decisions can be checked in the cup.
#
# Stored as one JSON object per line in tasting-log.jsonl next to the roasts (the shared roast folder), so it travels
# with them; append-only, a line that cannot be read is skipped. QSettings 'RoastAssist/tastingLog' overrides the path.
#
# Nothing in the file is ever rewritten. A tasting is corrected by a later line that names it ('replaces': its id) and
# is read in its place; it is taken out by a later line {'removes': its id}. The lines before stay as they were
# written, so the roast archive keeps every version, and a slip can be put right by hand.
#
# Dose, yield, time and water temperature are numbers or left empty: what is not a number is not saved (a lone '.'
# in the dose was, in the build before, and the log then failed at every opening). A grind setting may be any text.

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
import json
import math
import time
import uuid
import logging
import datetime
import threading
from pathlib import Path
from typing import Final, Any, TYPE_CHECKING, override

from PyQt6.QtCore import Qt, QSettings, QTimer
from PyQt6.QtGui import QShowEvent, QResizeEvent
from PyQt6.QtWidgets import (QApplication, QLabel, QPushButton, QVBoxLayout, QHBoxLayout, QGridLayout, QDialog,
    QComboBox, QLineEdit, QListWidget, QListWidgetItem, QButtonGroup, QScrollArea, QWidget, QSizePolicy)

from artisanlib.hold_button import HoldButton
from artisanlib.roast_history import normalize_bean

if TYPE_CHECKING:
    from artisanlib.main import ApplicationWindow # pylint: disable=unused-import
    from artisanlib.roast_assist import RoastAssist # pylint: disable=unused-import

_log: Final[logging.Logger] = logging.getLogger(__name__)

FILE_NAME: Final[str] = 'tasting-log.jsonl'
METHODS: Final[list[str]] = ['Espresso', 'Pour-over', 'Batch brew', 'French press', 'AeroPress', 'Cupping']
VERDICTS: Final[list[tuple[str, str]]] = [('under', 'Under-developed'), ('right', 'Right'), ('over', 'Over-developed')]
DESCRIPTORS: Final[list[str]] = ['Sour', 'Bright', 'Sweet', 'Balanced', 'Bitter', 'Ashy', 'Grassy', 'Flat', 'Astringent']
NUMBER_FIELDS: Final[list[tuple[str, str]]] = [('grind', 'Grind'), ('dose_g', 'Dose g'), ('yield_g', 'Yield g'),
    ('time_s', 'Time s'), ('water_c', 'Water °C')]
TEXT_FIELDS: Final[set[str]] = {'grind'} # of the number fields, those that may hold any text ('2.3.1', 'A5')
REFUSED_S: Final[float] = 1.0 # a file that could not be read is not tried again for this long; one missing is gone after it
SETTLE_S: Final[float] = 1.0 # after a tasting was said to be gone, Correct, Remove and Save wait this long


def mmss(seconds:float|None) -> str:
    if seconds is None:
        return '--:--'
    s = max(0, int(round(seconds)))
    return f'{s // 60}:{s % 60:02d}'


def roast_key(name:str) -> str:
    """The batch number at the start of a roast name ('160 India Natural ...' -> '160'), else the whole name."""
    first = str(name or '').strip().split(' ')[0]
    return first if first.isdigit() else str(name or '').strip()


def days_off_roast(roast_date:str, when:datetime.date) -> int|None:
    try:
        return (when - datetime.date.fromisoformat(str(roast_date)[:10])).days
    except ValueError:
        return None


class LogDamaged(OSError):
    """After a correction or a removal was written, the log did not read back as it should."""


class LogRefused(OSError):
    """The log could not be read just now (held by another program, or missing for a moment), so nothing was written."""

    def __init__(self) -> None:
        super().__init__('The tasting log cannot be read just now, so nothing was changed. Try again in a moment.')


class TastingLog:
    """Thread-safe, append-only JSON-lines log of tastings."""

    def __init__(self, path:str) -> None:
        self.path = path
        self.lock = threading.Lock()
        # the tastings as last read, with the file's size and time then: the dialog asks for them once for every roast
        # it lists, and the file is read once for all of that (call with the lock held)
        self.read_key:tuple[int, int]|None = None
        self.read_entries:list[dict[str, Any]] = []
        self.refused_at:float|None = None # when the last try to read the file failed; None if it was read
        self.there = False # the file was read or written: if it is missing now, it may only be so for a moment
        self.missing_at:float|None = None # since when it is

    # Every line of the file that can be read, as written (call with the lock held). What cannot be read is skipped
    # and stays in the file as it is: a line that is no JSON object (half-written, glued to another, nested too
    # deep), and bytes that are not UTF-8 (a line cut inside a character, a file saved in another encoding), which
    # are read as marks and not refused. A mark at the file's start (an editor's 'UTF-8 with BOM') is no part of
    # the first line. A file that cannot be read, or not to its end, is an OSError and never a shorter list
    def lines(self) -> list[dict[str, Any]]:
        out:list[dict[str, Any]] = []
        with open(self.path, encoding='utf-8-sig', errors='replace') as f:
            for raw in f:
                line = raw.strip()
                if not line:
                    continue
                try:
                    e = json.loads(line)
                    if isinstance(e, dict):
                        out.append(e)
                except (ValueError, RecursionError):
                    _log.debug('tasting log: skipped an unreadable line')
        return out

    # The tastings as they stand, oldest first: a correction in the place of the tasting it corrects, a tasting
    # taken out left out. In one pass, whatever the number of corrections: a place is found by its id, not looked for
    # (of two tastings with one id, a line copied by hand, the first that is still there is meant, as it always was)
    @staticmethod
    def resolved(lines:list[dict[str, Any]]) -> list[dict[str, Any]]:
        slots:list[dict[str, Any]|None] = []
        places:dict[str, list[int]] = {} # id -> where the tastings with it are, first to last (popped from the front)
        def place(entry_id:Any) -> int:
            at = places.get(entry_id) if isinstance(entry_id, str) and entry_id else None
            return at[0] if at else -1
        def leave(entry_id:str, i:int) -> None:
            at = places[entry_id]
            at.remove(i) # the first of them: one step
            if not at:
                del places[entry_id]
        def enter(e:dict[str, Any], i:int) -> None:
            entry_id = e.get('id')
            if isinstance(entry_id, str) and entry_id:
                at = places.setdefault(entry_id, [])
                at.append(i)
                if len(at) > 1 and at[-2] > i:
                    at.sort()
        for e in lines:
            if 'removes' in e:
                i = place(e.get('removes'))
                if i >= 0:
                    leave(e['removes'], i)
                    slots[i] = None
            elif 'replaces' in e:
                i = place(e.get('replaces'))
                if i >= 0:
                    leave(e['replaces'], i)
                    slots[i] = e
                    enter(e, i)
                else: # the tasting it corrects is not in the file (any more): what was tasted is still listed
                    slots.append(e)
                    enter(e, len(slots) - 1)
            else:
                slots.append(e)
                enter(e, len(slots) - 1)
        return [e for e in slots if e is not None]

    # Call with the lock held. The file is read again only when its size or its time has changed. If it cannot be read
    # (a sync or a virus scanner holds it, the synced drive is away), the tastings last read stay, refused_at says so,
    # and it is tried again after REFUSED_S: the dialog asks once for every roast it lists, on the window's thread, and
    # a refusal may be slow. A file that is not in its folder is an empty log, see away()
    def current(self) -> list[dict[str, Any]]:
        if self.refused_at is not None and time.monotonic() - self.refused_at < REFUSED_S:
            return self.read_entries
        try:
            try:
                st = os.stat(self.path)
                key = (st.st_size, st.st_mtime_ns)
                if key != self.read_key:
                    self.read_entries = self.resolved(self.lines())
                    self.read_key = key
                self.there = True
                self.missing_at = None
            except FileNotFoundError:
                if not os.path.isdir(os.path.dirname(os.path.abspath(self.path))) or self.away():
                    raise
                self.read_entries = []
                self.read_key = None
                self.there = False
                self.missing_at = None
            self.refused_at = None
        except OSError as e:
            self.refused_at = time.monotonic()
            _log.debug(e)
        return self.read_entries

    # Call with the lock held, when the file is not in its folder: whether it may only be missing for a moment. A sync
    # may delete the old file before it puts the new one there, so a file that was there is gone only if it is still
    # missing after REFUSED_S. One that never was is not there: the first tasting is saved at once
    def away(self) -> bool:
        if not self.there:
            return False
        if self.missing_at is None:
            self.missing_at = time.monotonic()
        return time.monotonic() - self.missing_at < REFUSED_S

    # whether the log cannot be read just now: what is listed is then what was last read (nothing, if it never was)
    def refused(self) -> bool:
        with self.lock:
            self.current()
            return self.refused_at is not None

    # each caller has the tastings to itself: what it does to them changes nothing for the next
    def entries(self) -> list[dict[str, Any]]:
        with self.lock:
            return [dict(e) for e in self.current()]

    # Call with the lock held. A file that does not end with a line end (saved so by an editor, or with a
    # half-written last line) gets one first: the new line was glued to the last one otherwise, and neither could
    # be read (a removal then hid the last tasting and not the one it named). LogRefused, and nothing written, if the
    # file cannot be read or is missing for a moment: the sync would put its own in the place of a new one
    def write(self, line:dict[str, Any]) -> None:
        folder = Path(self.path).parent
        if self.there and not folder.is_dir():
            raise LogRefused # the synced drive is away: no second log is started in its place
        folder.mkdir(parents=True, exist_ok=True)
        ended = True
        try:
            with open(self.path, 'rb') as f:
                f.seek(0, os.SEEK_END)
                if f.tell() > 0:
                    f.seek(-1, os.SEEK_END)
                    ended = f.read(1) == b'\n'
        except FileNotFoundError as e:
            if self.away():
                raise LogRefused from e
        except OSError as e:
            raise LogRefused from e
        with open(self.path, 'a', encoding='utf-8') as f:
            f.write(('' if ended else '\n') + json.dumps(line, ensure_ascii=False) + '\n')
        self.read_key = None
        self.refused_at = None
        self.there = True
        self.missing_at = None

    @staticmethod
    def now() -> str:
        return datetime.datetime.now().astimezone().isoformat(timespec='seconds')

    def add(self, entry:dict[str, Any]) -> dict[str, Any]:
        e = {k: v for k, v in entry.items() if v not in (None, '', [])}
        e.setdefault('id', uuid.uuid4().hex[:12])
        e.setdefault('recorded', self.now())
        with self.lock:
            self.write(e)
            self.read_entries = [*self.read_entries, dict(e)] # listed even if the file cannot be read just after
        return e

    # Call with the lock held. The one tasting with that id as it now stands, and where it is among them; None if
    # there is none, or more than one (a line copied by hand: which of them is meant cannot be told, so neither is
    # changed). LogRefused if the log cannot be read: whether it is there is then not known
    def only(self, entry_id:str) -> tuple[int, dict[str, Any]]|None:
        entries = self.current()
        if self.refused_at is not None:
            raise LogRefused
        found = [(i, e) for i, e in enumerate(entries) if e.get('id') == entry_id] if entry_id else []
        return found[0] if len(found) == 1 else None

    # Call with the lock held, after a correction or a removal was written: the log, read again, is what it was but
    # for that one tasting. If it is not (the line did not arrive whole, or the file was changed under it), that is
    # said and not passed over: 'Removed' is never said of a tasting while another one went.
    # If the log cannot be read just then (a sync takes a file as soon as it is written to), the change was still
    # written: it counts, and is listed, or it would be made a second time. refused() then says it was not checked.
    # A correction that is in the log as read back is made too, whatever else changed (another computer's line came
    # between): reported as damage, it was saved a second time
    def check(self, expected:list[dict[str, Any]], correction:dict[str, Any]|None = None) -> None:
        def text(entries:list[dict[str, Any]]) -> list[str]: # as written: a value that is not equal to itself (NaN) is the same value
            return [json.dumps(e, sort_keys=True, default=str) for e in entries]
        now = self.current()
        if self.refused_at is not None:
            self.read_entries = expected
            return
        found = text(now)
        if found != text(expected) and (correction is None or text([correction])[0] not in found):
            raise LogDamaged('Check the tasting log: after writing to it, it does not read back as it should. Nothing was erased ('
                + os.path.basename(self.path) + ').')

    # The tasting with that id as it should have been saved: a new line that is read in its place. When it was
    # tasted ('recorded') and who logged it ('source') stay; 'corrected' is when it was put right.
    # None, and nothing written, if there is no such tasting (any more), or more than one with that id
    def replace(self, entry_id:str, entry:dict[str, Any]) -> dict[str, Any]|None:
        e = {k: v for k, v in entry.items() if v not in (None, '', []) and k not in {'id', 'replaces', 'removes', 'recorded', 'corrected'}}
        with self.lock:
            found = self.only(entry_id)
            if found is None:
                return None
            at, old = found
            e['id'] = uuid.uuid4().hex[:12]
            e['replaces'] = entry_id
            e['recorded'] = old.get('recorded') or self.now()
            if old.get('source') and 'source' not in e:
                e['source'] = old['source']
            e['corrected'] = self.now()
            expected = list(self.read_entries)
            expected[at] = e
            self.write(e)
            self.check(expected, e)
        return dict(e)

    # The tasting with that id is no longer listed (its line stays in the file, with a line after it that says so).
    # False, and nothing written, if there is no such tasting (any more), or more than one with that id
    def remove(self, entry_id:str) -> bool:
        with self.lock:
            found = self.only(entry_id)
            if found is None:
                return False
            expected = list(self.read_entries)
            del expected[found[0]]
            self.write({'removes': entry_id, 'recorded': self.now()})
            self.check(expected)
        return True

    # how many tastings as they now stand have that id (more than one: a line copied by hand)
    def count(self, entry_id:Any) -> int:
        if not isinstance(entry_id, str) or not entry_id:
            return 0
        with self.lock:
            return sum(1 for e in self.current() if e.get('id') == entry_id)

    # newest first
    def query(self, roast:str = '', bean:str = '', method:str = '', limit:int = 50) -> list[dict[str, Any]]:
        rows = []
        for e in reversed(self.entries()):
            if roast and roast_key(e.get('roast', '')) != roast_key(roast):
                continue
            if bean and normalize_bean(bean) not in normalize_bean(e.get('bean', '')):
                continue
            if method and str(e.get('method', '')).lower() != method.lower():
                continue
            rows.append(e)
            if len(rows) >= limit:
                break
        return rows

    def for_roast(self, name:str) -> list[dict[str, Any]]:
        return self.query(roast=name, limit=100)

    def grinders(self) -> list[str]:
        seen:list[str] = []
        for e in reversed(self.entries()):
            g = str(e.get('grinder', '')).strip()
            if g and g not in seen:
                seen.append(g)
        return seen


def default_path(history_folder:str) -> str:
    stored = str(QSettings().value('RoastAssist/tastingLog', '', type=str) or '')
    if stored:
        return stored
    folder = history_folder if history_folder and os.path.isdir(history_folder) else os.path.expanduser('~')
    return os.path.join(folder, FILE_NAME)


def number_of(v:Any) -> float|None:
    """A value of the log as a number, None if it is none (the log is a file anyone may have written: an older build,
    an agent, a hand)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return float(v)


def shown(v:Any) -> str:
    """A value of the log as it is shown in a field or a line: a number short ('18', '12.5'), anything else as its
    text."""
    n = number_of(v)
    if n is not None:
        return f'{n:g}'
    return '' if v is None or isinstance(v, (bool, list, dict)) else ' '.join(str(v).split())


def describe(e:dict[str, Any]) -> str:
    """One line for a tasting, eg. 'Espresso · Niche 12 · 18→36 g in 28 s · 4/5 · right · sweet, bright'.
    It never fails on what a log may hold: what should be a number and is not is shown as it is, to be corrected."""
    try:
        parts = [shown(e.get('method'))]
        g = ' '.join(x for x in (shown(e.get('grinder')), shown(e.get('grind'))) if x)
        if g:
            parts.append(g)
        dose, out, t = number_of(e.get('dose_g')), number_of(e.get('yield_g')), number_of(e.get('time_s'))
        if dose and out:
            parts.append(f'{dose:g}→{out:g} g' + (f' in {t:g} s' if t else '') + f' (1:{out / dose:.1f})')
        elif t:
            parts.append(f'{t:g} s')
        for key, label in (('dose_g', 'dose'), ('yield_g', 'yield'), ('time_s', 'time')): # not numbers: as they are
            if number_of(e.get(key)) is None and shown(e.get(key)):
                parts.append(f'{label} “{shown(e.get(key))}”')
        if shown(e.get('score')):
            parts.append(f"{shown(e.get('score'))}/5")
        if shown(e.get('development')):
            parts.append(shown(e.get('development')))
        words = e.get('descriptors')
        if isinstance(words, str):
            words = [words]
        if isinstance(words, list):
            tastes = ', '.join(w for w in (shown(x) for x in words) if w).lower()
            if tastes:
                parts.append(tastes)
        if shown(e.get('notes')):
            parts.append(f"“{shown(e.get('notes'))}”")
        return ' · '.join(p for p in parts if p)
    except Exception as ex: # pylint: disable=broad-except # the log opens whatever one of its lines holds
        _log.exception(ex)
        return '(a tasting that cannot be shown)'


class ElidedLabel(QLabel):
    """One line of plain text, cut short with '…' where the label ends: it never asks for more width or a second
    line, however long a tasting's notes are. .full is the whole text."""

    def __init__(self) -> None:
        super().__init__()
        self.full = ''
        self.setTextFormat(Qt.TextFormat.PlainText) # it shows tasting notes: never as markup
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def set_full(self, text:str) -> None:
        self.full = text
        self.elide()

    def elide(self) -> None:
        self.setText(self.fontMetrics().elidedText(self.full, Qt.TextElideMode.ElideRight, max(0, self.width() - 2)))

    @override
    def resizeEvent(self, a0:QResizeEvent|None) -> None: # pylint: disable=invalid-name
        super().resizeEvent(a0)
        self.elide()


class TastingDialog(QDialog):
    """Log a tasting of a past roast with the brew and grind settings; shows the last tasting of the same bean and
    method to start from."""

    def __init__(self, aw:'ApplicationWindow', assist:'RoastAssist', mm:float) -> None:
        super().__init__(aw)
        from artisanlib.roast_assist import touch_style
        from artisanlib.touch_theme import dialog_room
        self.aw = aw
        self.assist = assist
        self.log = assist.tastings
        self.setWindowTitle(QApplication.translate('Form Caption', 'Tasting and grind log'))
        h = int(round(9 * mm))
        self.setStyleSheet(touch_style(mm))
        s = QSettings()
        last_method = str(s.value('RoastAssist/tastingMethod', 'Espresso', type=str))
        last_grinder = str(s.value('RoastAssist/tastingGrinder', '', type=str))

        # roast to taste
        self.roasts = QListWidget()
        self.roasts.setObjectName('tasting_roasts')
        self.roasts_height = int(3.2 * h)
        self.roasts.setMaximumHeight(self.roasts_height)
        for r in assist.history.roasts()[:40]:
            item = QListWidgetItem(self.roast_text(r))
            item.setData(Qt.ItemDataRole.UserRole, r)
            self.roasts.addItem(item)
        self.roast_info = QLabel()
        self.roast_info.setObjectName('tasting_roast_info')
        self.roast_info.setWordWrap(True)
        self.roast_info.setTextFormat(Qt.TextFormat.PlainText)

        # the tastings of that roast already in the log, one at a time, newest first: to be corrected (the form is
        # filled with it, and Save puts the correction in its place) or taken out (held: a tap only says so)
        # (on one line, beside the roast's figures: with them it is as tall as its buttons, so the dialog is no
        # taller than it was when a roast had a tasting, and it has to fit the roaster's screen without scrolling)
        self.earlier = ElidedLabel()
        self.earlier.setObjectName('tasting_earlier')
        self.older_button = QPushButton('Older')
        self.older_button.setObjectName('tasting_older')
        self.older_button.clicked.connect(lambda _=False: self.show_older())
        self.correct_button = QPushButton('Correct')
        self.correct_button.setObjectName('tasting_correct')
        self.correct_button.clicked.connect(lambda _=False: self.start_correction())
        self.remove_button = HoldButton('Remove (hold)')
        self.remove_button.setObjectName('tasting_remove')
        self.remove_button.needs_hold = lambda: True
        self.remove_button.acted.connect(self.remove_shown)
        self.remove_button.let_go.connect(lambda: self.message.setText('Hold Remove to take this tasting out of the log.'))
        for b in (self.older_button, self.correct_button, self.remove_button):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.earlier_entries:list[dict[str, Any]] = [] # of the roast chosen, newest first
        self.earlier_at = 0 # the one shown
        self.editing:dict[str, Any]|None = None # the tasting being corrected: Save replaces it
        self.moved_at:float|None = None # when the tasting shown was found gone, and the next took its place

        # method
        self.method_group = QButtonGroup(self)
        self.method_group.setExclusive(True)
        mrow = QHBoxLayout()
        for m in METHODS:
            b = QPushButton(m)
            b.setObjectName(f"tasting_method_{m.lower().replace(' ', '_').replace('-', '_')}")
            b.setCheckable(True)
            b.setChecked(m == last_method)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.method_group.addButton(b)
            mrow.addWidget(b)
        self.edit_method = '' # while correcting: the method the tasting was saved with
        self.method_untouched = True # and whether no method button was tapped since
        self.method_group.buttonClicked.connect(lambda _: self.method_tapped())

        # grinder and numbers
        self.grinder = QComboBox()
        self.grinder.setObjectName('tasting_grinder')
        self.grinder.setEditable(True)
        self.grinder.addItems(self.log.grinders())
        self.grinder.setCurrentText(last_grinder)
        self.fields:dict[str, QLineEdit] = {}
        grid = QGridLayout()
        for col, (key, label) in enumerate(NUMBER_FIELDS):
            b = QPushButton(label)
            b.setObjectName(f'tasting_select_{key}')
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            f = QLineEdit()
            f.setObjectName(f'tasting_{key}')
            f.setAlignment(Qt.AlignmentFlag.AlignCenter)
            b.clicked.connect(lambda _=False, w=f: self.select(w))
            grid.addWidget(b, 0, col)
            grid.addWidget(f, 1, col)
            self.fields[key] = f
        self.target:QLineEdit = self.fields['grind']
        # keypad (2 rows of 6) with the grind steps at its right end
        keypad = QGridLayout()
        for i, key in enumerate(['7', '8', '9', '4', '5', '6', '1', '2', '3', '.', '0', '⌫']):
            b = QPushButton(key)
            b.setObjectName(f'tasting_key_{key}')
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _=False, k=key: self.key(k))
            keypad.addWidget(b, i // 6, i % 6)
        for i, (label, delta) in enumerate((('−1', -1.0), ('+1', 1.0), ('−0.5', -0.5), ('+0.5', 0.5))):
            b = QPushButton(label)
            b.setObjectName(f'tasting_step_{label}')
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _=False, d=delta: self.step(d))
            keypad.addWidget(b, i // 2, 6 + i % 2)

        self.last = QLabel()
        self.last.setTextFormat(Qt.TextFormat.PlainText) # it shows tasting notes: never as markup
        self.last.setObjectName('tasting_last')
        self.last.setWordWrap(True)
        self.use_last = QPushButton('Start from last')
        self.use_last.setObjectName('tasting_use_last')
        self.use_last.clicked.connect(self.fill_last)
        self.last_entry:dict[str, Any]|None = None

        # verdicts
        self.score_group = QButtonGroup(self)
        srow = QHBoxLayout()
        srow.addWidget(QLabel('Score'))
        for n in range(1, 6):
            b = QPushButton(str(n))
            b.setObjectName(f'tasting_score_{n}')
            b.setCheckable(True)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.score_group.addButton(b, n)
            srow.addWidget(b)
        self.dev_group = QButtonGroup(self)
        drow = QHBoxLayout()
        drow.addWidget(QLabel('Development'))
        for i, (key, label) in enumerate(VERDICTS):
            b = QPushButton(label)
            b.setObjectName(f'tasting_dev_{key}')
            b.setCheckable(True)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.dev_group.addButton(b, i)
            drow.addWidget(b)
        self.descriptor_buttons:list[QPushButton] = []
        crow = QGridLayout()
        for i, d in enumerate(DESCRIPTORS):
            b = QPushButton(d)
            b.setObjectName(f'tasting_taste_{d.lower()}')
            b.setCheckable(True)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            crow.addWidget(b, 0, i)
            self.descriptor_buttons.append(b)
        self.notes = QLineEdit()
        self.notes.setObjectName('tasting_notes')
        self.notes.setPlaceholderText('notes: what you tasted, what to change next time')
        self.message = QLabel()
        self.message.setObjectName('tasting_message')
        self.message.setWordWrap(True)

        save = QPushButton(QApplication.translate('Button', 'Save'))
        save.setObjectName('tasting_save')
        save.setDefault(True)
        save.clicked.connect(self.save)
        close = QPushButton(QApplication.translate('Button', 'Close'))
        close.setObjectName('tasting_close')
        close.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addWidget(self.message, 1)
        buttons.addWidget(close)
        buttons.addWidget(save)

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.addWidget(QLabel('Roast'))
        layout.addWidget(self.roasts)
        erow = QHBoxLayout()
        about = QVBoxLayout()
        about.setSpacing(0)
        about.addWidget(self.roast_info)
        about.addWidget(self.earlier)
        erow.addLayout(about, 1)
        erow.addWidget(self.older_button)
        erow.addWidget(self.correct_button)
        erow.addWidget(self.remove_button)
        layout.addLayout(erow)
        layout.addWidget(QLabel('Brew method'))
        layout.addLayout(mrow)
        lrow = QHBoxLayout()
        lrow.addWidget(self.last, 1)
        lrow.addWidget(self.use_last)
        layout.addLayout(lrow)
        grow = QHBoxLayout()
        grow.addWidget(QLabel('Grinder'))
        grow.addWidget(self.grinder, 1)
        layout.addLayout(grow)
        layout.addLayout(grid)
        layout.addLayout(keypad)
        vrow = QHBoxLayout() # score and development verdict share a row
        vrow.addLayout(srow, 5)
        vrow.addSpacing(int(3 * mm))
        vrow.addLayout(drow, 6)
        layout.addLayout(vrow)
        layout.addWidget(QLabel('Taste'))
        layout.addLayout(crow)
        layout.addWidget(self.notes)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        outer = QVBoxLayout(self)
        dialog_room(outer, mm)
        outer.addWidget(scroll, 1)
        outer.addLayout(buttons)
        self.mm = mm
        self.body = body
        self.scroll_area = scroll
        self.save_button = save
        self.resize(int(200 * mm), int(165 * mm))

        self.roasts.currentRowChanged.connect(lambda _: self.update_roast())
        if self.roasts.count():
            self.roasts.setCurrentRow(self.default_row())
        self.update_roast()

    # as tall as the content, up to the screen (it scrolls only on a smaller screen); measured once shown, when the
    # touch-size style sheet has been applied to the buttons
    @override
    def showEvent(self, a0:QShowEvent|None) -> None: # pylint: disable=invalid-name
        super().showEvent(a0)
        QTimer.singleShot(0, self.fit_height)

    def fit_height(self) -> None:
        self.earlier.elide() # with the font the style sheet gave it
        self.balance_height() # and the heights
        screen = self.screen()
        if screen is None:
            return
        available = screen.availableGeometry()
        frame = self.frameGeometry().height() - self.height()
        wanted = self.body.sizeHint().height() + self.save_button.sizeHint().height() + int(12 * self.mm)
        height = min(available.height() - frame, wanted)
        if wanted <= height: # nothing to scroll: else the scroll bar of the first, lower size covers the right edge for a moment
            self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.resize(self.width(), height)
        top = max(available.top(), min(self.frameGeometry().top(), available.bottom() - height - frame))
        self.move(self.frameGeometry().left(), top)

    # the roast most likely tasted now: the newest one that is at least a day old, else the newest
    def default_row(self) -> int:
        today = datetime.datetime.now().astimezone().date()
        for i in range(self.roasts.count()):
            item = self.roasts.item(i)
            r = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
            age = days_off_roast(r.get('date', ''), today) if r else None
            if age is not None and age >= 1:
                return i
        return 0

    def roast(self) -> dict[str, Any]|None:
        item = self.roasts.currentItem()
        r = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        return r if isinstance(r, dict) else None

    def method(self) -> str:
        b = self.method_group.checkedButton()
        return b.text() if b is not None else ''

    # a roast's line in the list: '#160 India Natural · 2026-10-24 · 3 d off roast · 2 tastings'
    def roast_text(self, r:dict[str, Any]) -> str:
        age = days_off_roast(r.get('date', ''), datetime.datetime.now().astimezone().date())
        n = len(self.log.for_roast(r['name']))
        return (f"#{roast_key(r['name'])} {r['bean']} · {r.get('date', '')}" + (f' · {age} d off roast' if age is not None else '')
            + (f' · {n} tasting' + ('s' if n != 1 else '') if n else ''))

    # the tastings of the roast chosen that are in the log, and the one of them shown
    def update_earlier(self, at:int = 0) -> None:
        r = self.roast()
        self.earlier_entries = self.log.for_roast(r['name']) if r is not None else []
        n = len(self.earlier_entries)
        self.earlier_at = max(0, min(at, n - 1))
        for w in (self.earlier, self.correct_button, self.remove_button):
            w.setVisible(n > 0)
        self.older_button.setVisible(n > 1 and self.editing is None) # while one is corrected, it is the one shown
        e = self.shown_earlier()
        if e is not None:
            self.earlier.set_full(f'Tasted before ({self.earlier_at + 1} of {n}): {describe(e)}')
            # a line written or copied by hand may have no id, or another line's: it is shown only
            can_change = self.log.count(e.get('id')) == 1
            self.correct_button.setEnabled(can_change)
            self.remove_button.setEnabled(can_change)
        else:
            self.earlier.set_full('')
        self.balance_height()

    # The buttons beside the tasting shown are a little taller than the two lines of text they stand beside: the list
    # of roasts gives up that much, so the dialog is exactly as tall with them as without (it fits the roaster's
    # screen without scrolling, and the end-to-end test refuses a build whose buttons are cut off)
    def balance_height(self) -> None:
        extra = 0
        if not self.correct_button.isHidden():
            # the figures' height at the width they have (a label that may wrap hints at two lines before it is laid out)
            width = self.roast_info.width()
            info = self.roast_info.heightForWidth(width) if self.isVisible() and width > 0 else self.roast_info.fontMetrics().lineSpacing()
            extra = max(0, self.correct_button.sizeHint().height() - info - self.earlier.sizeHint().height())
        self.roasts.setMaximumHeight(max(self.roasts_height // 2, self.roasts_height - extra))

    def shown_earlier(self) -> dict[str, Any]|None:
        return self.earlier_entries[self.earlier_at] if 0 <= self.earlier_at < len(self.earlier_entries) else None

    def show_older(self) -> None:
        if self.editing is not None: # the tasting shown stays the one the form corrects
            return
        n = len(self.earlier_entries)
        self.update_earlier((self.earlier_at + 1) % n if n else 0) # after the oldest, the newest again

    # Whether the tasting shown cannot be corrected or taken out now, which is always said. If the log cannot be read,
    # everything stays as it is. If the tasting has left the log since it was shown (on another computer that shares
    # the roast folder, or by hand), what the log now holds is shown, and a correction of it is over
    def gone(self, e:dict[str, Any]) -> bool:
        if self.log.refused():
            self.message.setText(str(LogRefused()))
            return True
        n = self.log.count(e.get('id'))
        if n == 1:
            return False
        if n > 1 or not e.get('id'): # a line copied or written by hand
            self.message.setText('That tasting is in the log more than once, or has no id, so it cannot be changed here.')
        else:
            text = 'That tasting is no longer in the log: it was taken out or corrected elsewhere.'
            if self.editing is not None:
                self.end_correction()
                text += ' Save now logs what you typed as a new tasting.'
            self.message.setText(text)
            self.moved_at = time.monotonic()
        self.show_log()
        return True

    # Just after a tasting was said to be gone: a second tap was meant for what was there before, and comes before the
    # message can be read (Correct and Remove would take the next tasting, Save would log a copy)
    def settling(self) -> bool:
        return self.moved_at is not None and time.monotonic() - self.moved_at < SETTLE_S

    # what the log now holds: the count of the roast chosen, its tastings, and the last one of the method
    def show_log(self) -> None:
        item = self.roasts.currentItem()
        r = self.roast()
        if item is not None and r is not None:
            item.setText(self.roast_text(r))
        self.update_earlier(self.earlier_at)
        self.update_last()

    # The form holds the tasting shown, as it was saved, and Save puts what the form then holds in its place. The
    # roast stays the one chosen: choosing another roast, or Close, leaves the tasting as it was
    def start_correction(self) -> None:
        e = self.shown_earlier()
        if e is None or self.settling() or self.gone(e):
            return
        self.editing = e
        self.older_button.setVisible(False) # the tasting shown above stays this one until the correction is over
        method = shown(e.get('method'))
        for b in self.method_group.buttons():
            if b.text() == method:
                b.setChecked(True)
        self.edit_method = method # kept if it is none of the buttons' (an agent may have logged another)
        self.method_untouched = True
        self.grinder.setCurrentText(shown(e.get('grinder')))
        for key, f in self.fields.items():
            f.setText(shown(e.get(key)))
        for group, checked in ((self.score_group, self.score_group.button(e['score']) if isinstance(e.get('score'), int)
                and not isinstance(e.get('score'), bool) else None),
                (self.dev_group, next((self.dev_group.button(i) for i, (key, _) in enumerate(VERDICTS) if key == e.get('development')), None))):
            group.setExclusive(False) # to leave none of them chosen
            for b in group.buttons():
                b.setChecked(b is checked)
            group.setExclusive(True)
        words = e.get('descriptors')
        chosen = {shown(w).lower() for w in (words if isinstance(words, list) else [words])}
        for b in self.descriptor_buttons:
            b.setChecked(b.text().lower() in chosen)
        self.notes.setText(shown(e.get('notes')))
        self.save_button.setText('Save correction')
        self.message.setText('Correcting the tasting shown above: Save puts this in its place, Close leaves it as it was.')
        self.update_last()

    def end_correction(self) -> None:
        self.editing = None
        self.edit_method = ''
        self.method_untouched = True
        self.older_button.setVisible(len(self.earlier_entries) > 1)
        self.save_button.setText(QApplication.translate('Button', 'Save'))

    # held: the tasting shown is taken out of the log (its line stays in the file, see TastingLog.remove)
    def remove_shown(self) -> None:
        e = self.shown_earlier()
        if e is None or self.settling() or self.gone(e):
            return
        try:
            removed = self.log.remove(str(e['id']))
        except OSError as err:
            self.message.setText(str(err) if isinstance(err, (LogDamaged, LogRefused)) else f'Not removed: {err}')
            if isinstance(err, LogDamaged): # what the log now holds, whatever that is; else nothing was written
                if self.editing is not None:
                    self.end_correction()
                self.show_log()
            return
        if not removed: # it left the log in this very moment
            self.message.setText('Not removed. Try again.')
            self.gone(e)
            return
        if self.editing is not None and self.editing.get('id') == e.get('id'):
            self.end_correction() # what the form holds is a new tasting now
        text = f"#{roast_key(e.get('roast', ''))} {describe(e)}"
        unchecked = self.unchecked()
        self.message.setText(f'Removed{unchecked}: {text}')
        self.show_log()
        self.aw.sendmessage(f'Tasting removed{unchecked}: {text}')
        self.assist.tasting_saved({'removes': e['id']}) # the roast archive keeps the log as it now is

    # said with a change that was written while the log could not be read back
    def unchecked(self) -> str:
        return ' (not checked: the log cannot be read just now)' if self.log.refused() else ''

    def update_roast(self) -> None:
        if self.editing is not None: # another roast: the tasting that was being corrected is left as it was
            self.end_correction()
            self.message.setText('')
        r = self.roast()
        self.update_earlier()
        if self.log.refused():
            self.message.setText('The tasting log could not be read, so tastings may be missing here. Close this and open it again in a moment.')
        if r is None:
            self.roast_info.setText('No roasts found in the roast folder.')
            self.update_last()
            return
        bits = [f"{int(r.get('weight_in_g') or 0)} g"]
        if r.get('fcs_time'):
            bits.append(f"FC {mmss(r['fcs_time'])}")
        if r.get('drop_time'):
            bits.append(f"drop {mmss(r['drop_time'])}")
        if r.get('dev_time') and r.get('dtr_pct') is not None:
            bits.append(f"development {mmss(r['dev_time'])} ({r['dtr_pct']:.0f} %)")
        if r.get('loss_pct') is not None:
            bits.append(f"loss {r['loss_pct']:.1f} %")
        self.roast_info.setText(' · '.join(bits))
        self.update_last()

    def method_tapped(self) -> None:
        self.method_untouched = False
        self.update_last()

    def update_last(self) -> None:
        r = self.roast()
        method = self.method()
        self.last_entry = None
        if r is not None and method:
            same = self.log.query(bean=r.get('bean', ''), method=method, limit=1) or self.log.query(method=method, limit=1)
            if same:
                self.last_entry = same[0]
        if self.last_entry is not None:
            e = self.last_entry
            which = 'this bean' if r and normalize_bean(e.get('bean', '')) == normalize_bean(r.get('bean', '')) else 'any bean'
            self.last.setText(f"Last {method.lower()} ({which}, #{roast_key(e.get('roast', ''))}): {describe(e)}")
        else:
            self.last.setText('' if not method or self.log.refused() else f'No earlier {method.lower()} tasting.')
        self.use_last.setEnabled(self.last_entry is not None)

    def fill_last(self) -> None:
        e = self.last_entry
        if e is None:
            return
        if e.get('grinder'):
            self.grinder.setCurrentText(str(e['grinder']))
        for key, f in self.fields.items():
            f.setText(shown(e.get(key)))

    def select(self, field:QLineEdit) -> None:
        self.target = field
        field.setFocus()

    def key(self, k:str) -> None:
        text = self.target.text()
        if k == '⌫':
            self.target.setText(text[:-1])
        elif k != '.' or '.' not in text:
            self.target.setText(text + k)

    def step(self, delta:float) -> None:
        f = self.target
        try:
            v = float(f.text().replace(',', '.') or 0)
        except ValueError:
            v = 0.0
        f.setText(f'{max(0.0, v + delta):g}')

    # What a number field holds: a number (a comma is a decimal point), None if empty, and for what is neither the
    # text itself. Only a grind setting is saved as text ('2.3.1', 'A5'): see invalid()
    @staticmethod
    def number(text:str) -> float|str|None:
        t = text.strip().replace(',', '.')
        if not t:
            return None
        try:
            v = float(t)
        except ValueError:
            return text.strip()
        return v if math.isfinite(v) else text.strip() # 'nan' and 'inf' are no numbers to brew by

    # The first field that holds what cannot be saved, with what to say about it; None if all can.
    # Dose, yield, time and water temperature are numbers from 0 up, or empty
    def invalid(self) -> tuple[QLineEdit, str]|None:
        labels = dict(NUMBER_FIELDS)
        for key, f in self.fields.items():
            v = self.number(f.text())
            if key not in TEXT_FIELDS and v is not None and (isinstance(v, str) or v < 0):
                return f, f'{labels[key]}: “{f.text().strip()}” is not a number. Put it right or empty it; nothing was saved.'
        return None

    def entry(self) -> dict[str, Any]|None:
        r = self.roast()
        if r is None:
            return None
        day = datetime.datetime.now().astimezone().date()
        method = self.method()
        if self.editing is not None: # a correction: of the day it was tasted, and with a method the buttons may not have
            try:
                day = datetime.datetime.fromisoformat(str(self.editing.get('recorded', ''))).date()
            except ValueError:
                pass
            if self.edit_method and not any(b.text() == self.edit_method for b in self.method_group.buttons()) and self.method_untouched:
                method = self.edit_method
        e:dict[str, Any] = {
            'roast': r['name'], 'bean': r.get('bean', ''), 'roast_date': r.get('date', ''),
            'days_off_roast': days_off_roast(r.get('date', ''), day),
            'method': method, 'grinder': self.grinder.currentText().strip(),
        }
        for key, f in self.fields.items():
            e[key] = self.number(f.text())
        if self.score_group.checkedId() > 0:
            e['score'] = self.score_group.checkedId()
        if self.dev_group.checkedId() >= 0:
            e['development'] = VERDICTS[self.dev_group.checkedId()][0]
        e['descriptors'] = [b.text() for b in self.descriptor_buttons if b.isChecked()]
        e['notes'] = ' '.join(self.notes.text().split())
        return e

    def save(self) -> None:
        if self.settling():
            return
        e = self.entry()
        if e is None:
            self.message.setText('Pick a roast first.')
            return
        wrong = self.invalid()
        if wrong is not None: # said, with the keypad on that field; the dialog stays open
            self.message.setText(wrong[1])
            self.select(wrong[0])
            return
        correcting = self.editing is not None
        try:
            saved = self.log.replace(str(self.editing.get('id', '')), e) if self.editing is not None else self.log.add(e)
        except OSError as err:
            self.message.setText(str(err) if isinstance(err, LogDamaged) else f'Not saved: {err}')
            if isinstance(err, LogDamaged): # what the log now holds, whatever that is; the form keeps what was typed
                self.end_correction()
                self.update_earlier()
            return
        if saved is None: # taken out or doubled meanwhile: which, gone() says
            self.message.setText('Not saved. Try again.')
            if self.editing is not None:
                self.gone(self.editing)
            return
        if not correcting: # a correction is of an earlier brew: it is not what the next tasting starts from
            s = QSettings()
            s.setValue('RoastAssist/tastingMethod', e.get('method', ''))
            s.setValue('RoastAssist/tastingGrinder', e.get('grinder', ''))
        self.aw.sendmessage(f"Tasting {'corrected' + self.unchecked() if correcting else 'saved'}: #{roast_key(e['roast'])} {describe(saved)}")
        self.assist.tasting_saved(saved)
        self.accept()
