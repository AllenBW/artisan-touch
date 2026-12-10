#
# ABOUT
# Roast plans per bean: what to aim for with a bean before there is a roast of it to compare with (and after, for
# what a past roast does not say: the roast level to drop at, a cue for the phase). Read from 'bean-plans.json' in
# the roast folder; QSettings 'RoastAssist/beanPlans' overrides the path.
#
#   {"plans": [{
#     "bean": "Honduras Pacavita Washed",          the bean as chosen in the roast setup
#     "about": "Washed, 1400-1700 m, ...",         shown in the roast setup
#     "weight_g": 1200,                            the batch size the plan is for
#     "reference": "160 India Natural 26-10-24_2055 1028",   a past roast to load as the background
#     "charge_et": 195,                            ET to charge at
#     "dry_time": "5:45", "fcs_time": "8:45",      after CHARGE, as m:ss or seconds
#     "fcs_bt": 188,                               BT at which first crack is expected
#     "dev_time": "2:15",                          first crack to DROP
#     "dtr_min": 20, "dtr_max": 25,                the drop window, in % of the roast time (both or neither)
#     "level": "City",                             the roast level to drop at (Half City, City, City+, Full City)
#     "cues": {"preheat": "...", "drying": "...", "maillard": "...", "development": "..."},
#     "actions": [{"at": "BT 175", "do": "Right element off"},        what to do during the roast, and when:
#                 {"at": "first crack", "do": "Center off, fan 120"}],  "BT 175", "ET 160", "8:30" (after CHARGE),
#                                                                       "DRY END" or "first crack", either "+ 0:30"
#     "lessons": [{"date": "2026-12-03", "roast": "#162", "text": "what the roast showed, and what to do next time"}]
#   }]}
#
# Only "bean" is required. The guide takes its targets from the plan, else from the background roast, else from the
# roasts of a similar batch size: the plan says what to aim for, a past roast what happened.
#
# A plan is written for one batch size ("weight_g"). For a batch more than 10 % off it, scaled() moves the DRY END
# and first crack times by what the roast history says of the two sizes (the ratio of their median times), and
# without enough roasts of both by a power of the weight ratio. The development time is kept: over 150 roasts on an
# FZ94 it hardly moved with the batch size (2:18 at 875 g, 2:00 at 1800 g) while first crack went from 5:58 to 12:54.
#
# Actions make a plan something to act on during the roast: the guide names the next one with a countdown ("Next:
# Right element off at BT 175 · in ~0:45") and says "NOW: Right element off" when its moment has come. A BT or ET
# action counts from two minutes after CHARGE (before, the probe still shows the empty drum).
#
# What is kept where. The plan is what to aim for next time, and its lessons are why: what earlier roasts of the bean
# showed, newest last (the roast setup shows the last one, the agent sees all). What a roast was aimed at is kept with
# that roast: at DROP the plan it was roasted to goes into the roast's notes (note()), so it is still there after the
# plan was changed. What came of it is added to the plan's lessons by the app once the roast is weighed (outcome(),
# save_lesson()): the marks and the loss next to what the plan had. The roast archive commits this file with the
# roasts, which keeps every version of a plan.
#
# The file is read when Artisan starts and each time the roast setup opens, never while the guide runs: the roast
# folder may be on a network or cloud drive.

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
import json
import logging
import tempfile
import threading
from collections.abc import Callable, Sequence
from typing import Final, Any

from artisanlib.roast_history import normalize_bean
from artisanlib.roast_level import ROAST_LEVELS

_log: Final[logging.Logger] = logging.getLogger(__name__)

FILE_NAME: Final[str] = 'bean-plans.json'
MAX_BYTES: Final[int] = 200_000 # a larger file is not a list of plans
BEAN_MAX: Final[int] = 80 # characters
ABOUT_MAX: Final[int] = 200
CUE_MAX: Final[int] = 70 # two lines of the guide
LESSON_MAX: Final[int] = 400 # characters of one lesson
LESSONS_MAX: Final[int] = 30 # lessons kept per plan (the newest)
ACTION_MAX: Final[int] = 34 # characters of what an action says to do: 'NOW: ' and it fit one line of the guide
ACTIONS_MAX: Final[int] = 12 # actions of a plan
ACTION_NOW_S: Final[float] = 45.0 # how long the guide says NOW once an action's moment has come
ACTION_RISE_S: Final[float] = 120.0 # a BT or ET action counts from this long after CHARGE
ACTION_ETA_SHOWN: Final[float] = 300.0 # a countdown longer than this is not shown
RISE_WINDOW_S: Final[float] = 90.0 # the rate a reading rises at is taken from its last this many seconds
RISE_MIN_SPAN_S: Final[float] = 30.0 # fewer seconds of readings than this give no rate
RISE_MIN: Final[float] = 0.5 # degrees per minute: slower than this is not rising
MARKS: Final[dict[str, tuple[str, str]]] = { # how a mark may be written in an action: (the mark, how it is shown)
    'charge': ('charge', 'CHARGE'), 'dry end': ('dry', 'DRY END'), 'dry': ('dry', 'DRY END'),
    'first crack': ('fcs', 'first crack'), 'fc': ('fcs', 'first crack'), 'fcs': ('fcs', 'first crack')}
_write_lock: Final[threading.Lock] = threading.Lock() # one writer of a plans file at a time
PHASES: Final[tuple[str, ...]] = ('preheat', 'drying', 'maillard', 'development')
SCALE_TOLERANCE: Final[float] = 0.10 # a batch within 10 % of the plan's batch size is roasted to the plan as written
SCALE_MIN_ROASTS: Final[int] = 5 # roasts of a batch size needed for its median times to scale a plan
SCALE_EXPONENT: Final[float] = 0.55 # else: time ~ weight ** this (least squares over the FZ94's roasts: 0.54 DRY END, 0.56 first crack)
SCALED_TIMES: Final[tuple[str, ...]] = ('dry_time', 'fcs_time')
TIMES: Final[tuple[str, ...]] = ('dry_time', 'fcs_time', 'dev_time')
# number: (lowest, highest) value taken
NUMBERS: Final[dict[str, tuple[float, float]]] = {'weight_g': (50, 100000), 'charge_et': (50, 600), 'fcs_bt': (100, 600),
    'dtr_min': (1, 60), 'dtr_max': (1, 60)}


def mmss(value:float|None) -> str:
    if value is None:
        return '--:--'
    s = max(0, int(round(value)))
    return f'{s // 60}:{s % 60:02d}'


def seconds(value:Any) -> float|None:
    """A time as seconds, from seconds or 'm:ss'; None if it is neither, or not within an hour."""
    if isinstance(value, str):
        m = re.fullmatch(r'\s*(\d{1,2}):([0-5]\d)\s*', value)
        if m is None:
            return None
        value = int(m.group(1)) * 60 + int(m.group(2))
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if 0 < value < 3600 else None


def text(value:Any, limit:int) -> str:
    return ' '.join(str(value).split())[:limit] if isinstance(value, str) else ''


def level_index(value:Any) -> int|None:
    """The index into ROAST_LEVELS of a level given by name ('City+') or index."""
    if isinstance(value, str):
        names = [name.lower() for name in ROAST_LEVELS]
        name = ' '.join(value.split()).lower()
        return names.index(name) if name in names else None
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < len(ROAST_LEVELS):
        return value
    return None


def parse_at(value:Any) -> dict[str, Any]|None:
    """When an action is due, from 'BT 175', 'ET 160', '8:30', 'DRY END', 'first crack' or a mark '+ 0:30'; None if it is
    none of these. 'at' is how it is shown."""
    if not isinstance(value, str):
        return None
    written = ' '.join(value.split()).lower()
    m = re.fullmatch(r'(bt|et) ?(\d{2,3}(?:\.\d)?)', written)
    if m:
        return {'kind': m.group(1), 'value': float(m.group(2)), 'at': f'{m.group(1).upper()} {float(m.group(2)):g}'}
    if seconds(written) is not None:
        return {'kind': 'time', 'value': seconds(written), 'at': mmss(seconds(written))}
    m = re.fullmatch(r'([a-z ]+?)(?: ?\+ ?(\d{1,2}:[0-5]\d))?', written)
    if m and m.group(1) in MARKS:
        mark, shown = MARKS[m.group(1)]
        offset = seconds(m.group(2)) or 0.0 if m.group(2) else 0.0
        return {'kind': 'mark', 'mark': mark, 'offset': offset, 'at': shown + (f' + {mmss(offset)}' if offset else '')}
    return None


def clean(raw:dict[str, Any]) -> dict[str, Any]|None:
    """A plan as the guide uses it: times in seconds, the level as an index, texts cut to length, and nothing that is
    not a plausible value. None without a bean."""
    bean = text(raw.get('bean'), BEAN_MAX)
    if not bean:
        return None
    plan:dict[str, Any] = {'bean': bean}
    for key, limit in (('about', ABOUT_MAX), ('reference', 120)):
        value = text(raw.get(key), limit)
        if value:
            plan[key] = value
    for key, (low, high) in NUMBERS.items():
        number = raw.get(key)
        if isinstance(number, (int, float)) and not isinstance(number, bool) and low <= number <= high:
            plan[key] = float(number)
    if not ('dtr_min' in plan and 'dtr_max' in plan and plan['dtr_min'] < plan['dtr_max']):
        plan.pop('dtr_min', None)
        plan.pop('dtr_max', None)
    for key in TIMES:
        s = seconds(raw.get(key))
        if s is not None:
            plan[key] = s
    if 'fcs_time' in plan and 'dev_time' in plan:
        plan['drop_time'] = plan['fcs_time'] + plan['dev_time']
    level = level_index(raw.get('level'))
    if level is not None:
        plan['level'] = level
    cues = raw.get('cues')
    if isinstance(cues, dict):
        kept = {phase: text(cues.get(phase), CUE_MAX) for phase in PHASES}
        kept = {phase: cue for phase, cue in kept.items() if cue}
        if kept:
            plan['cues'] = kept
    actions = raw.get('actions')
    if isinstance(actions, list):
        todo = []
        for item in actions:
            when = parse_at(item.get('at')) if isinstance(item, dict) else None
            what = text(item.get('do'), ACTION_MAX) if isinstance(item, dict) else ''
            if when is not None and what:
                todo.append({**when, 'do': what})
        if todo:
            plan['actions'] = todo[:ACTIONS_MAX]
    lessons = raw.get('lessons')
    if isinstance(lessons, list):
        learned = [{'date': text(item.get('date'), 10), 'roast': text(item.get('roast'), 40), 'text': text(item.get('text'), LESSON_MAX),
            'source': text(item.get('source'), 10)} for item in lessons if isinstance(item, dict)]
        learned = [{key: value for key, value in item.items() if value or key != 'source'} for item in learned if item['text']][-LESSONS_MAX:]
        if learned:
            plan['lessons'] = learned
    return plan


def time_to(times:Sequence[float], values:Sequence[float|None], target:float, window_s:float = RISE_WINDOW_S) -> tuple[float|None, float|None]:
    """The rate a reading rises at (degrees per minute: the slope of the least-squares line through its readings of the
    last window_s) and the seconds until it is at target at that rate. The rate is None when there are too few readings
    to tell; the seconds are None when the reading is at the target already or is not rising towards it. A line through
    a minute and a half of readings rides over the steps of a heater that cycles, where the last two readings do not."""
    points = [(float(t), float(v)) for t, v in zip(times[-400:], values[-400:], strict=False)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v != -1]
    if not points:
        return None, None
    points = [(t, v) for t, v in points if t >= points[-1][0] - window_s]
    if len(points) < 5 or points[-1][0] - points[0][0] < RISE_MIN_SPAN_S:
        return None, None
    mean_t, mean_v = sum(t for t, _ in points) / len(points), sum(v for _, v in points) / len(points)
    spread = sum((t - mean_t) ** 2 for t, _ in points)
    if spread <= 0:
        return None, None
    rate = 60 * sum((t - mean_t) * (v - mean_v) for t, v in points) / spread
    last = points[-1][1]
    if last >= target or rate < RISE_MIN:
        return rate, None
    return rate, 60 * (target - last) / rate


def due_in(action:dict[str, Any], t:float, bt:float|None, et:float|None, ror:float|None, marks:dict[str, float|None]) -> tuple[bool, float|None]:
    """Whether an action is due at roast time t, and the seconds until it is (None if that cannot be told)."""
    if action['kind'] in {'bt', 'et'}:
        reading = bt if action['kind'] == 'bt' else et
        if reading is None or t < ACTION_RISE_S:
            return False, None
        if reading >= action['value']:
            return True, 0.0
        return False, ((action['value'] - reading) / ror * 60 if action['kind'] == 'bt' and ror is not None and ror > 0.5 else None)
    if action['kind'] == 'time':
        return t >= action['value'], max(0.0, action['value'] - t)
    base = 0.0 if action['mark'] == 'charge' else marks.get(action['mark'])
    if base is None:
        return False, None
    return t >= base + action['offset'], max(0.0, base + action['offset'] - t)


def next_action(actions:Sequence[dict[str, Any]], t:float, bt:float|None, et:float|None, ror:float|None, marks:dict[str, float|None],
        reached:dict[int, float], settled:Callable[[dict[str, Any]], bool]|None = None) -> tuple[str, dict[str, Any], float|None]|None:
    """What the plan says to do now or next, at roast time t (seconds after CHARGE): ('now', action, 0) for ACTION_NOW_S
    from the moment an action is due, else ('next', action, seconds until it is due, None if that cannot be told),
    else None. marks: seconds after CHARGE of 'dry' and 'fcs' (None while not marked). reached: when each action (by
    its index) was first due, kept by the caller for the roast and filled in here. settled(action): whether what the
    action says is already so (the fan at that speed, the element off): it is then not said, or no longer."""
    now:dict[str, Any]|None = None
    coming:tuple[dict[str, Any], float|None]|None = None
    for i, action in enumerate(actions):
        due, eta = due_in(action, t, bt, et, ror, marks)
        if i in reached or due:
            reached.setdefault(i, t)
            if t - reached[i] <= ACTION_NOW_S and settled is not None and settled(action):
                reached[i] = t - ACTION_NOW_S - 1 # done, or it was so already: its moment is over
            if now is None and t - reached[i] <= ACTION_NOW_S:
                now = action
        elif coming is None:
            coming = (action, eta)
    if now is not None:
        return 'now', now, 0.0
    return ('next', coming[0], coming[1]) if coming is not None else None


def scaled(plan:dict[str, Any], weight_g:float, medians:Callable[[float], dict[str, Any]]|None = None) -> dict[str, Any]:
    """The plan for a batch of weight_g: itself if it is written for about that size (or for none), else a copy with
    the DRY END and first crack times moved to that size and 'scaled_from_g' set to the size it was written for.
    medians(weight) gives the median 'dry_time' and 'fcs_time' of the 'roasts' of a batch size."""
    base = plan.get('weight_g')
    if not base or weight_g <= 0 or abs(weight_g - base) <= SCALE_TOLERANCE * base:
        return plan
    here, there = (medians(weight_g), medians(base)) if medians is not None else ({}, {})
    enough = min(here.get('roasts') or 0, there.get('roasts') or 0) >= SCALE_MIN_ROASTS
    out = dict(plan)
    for key in SCALED_TIMES:
        if key in plan:
            a, b = here.get(key), there.get(key)
            ratio = a / b if enough and a and b else (weight_g / base) ** SCALE_EXPONENT
            out[key] = float(5 * round(plan[key] * min(max(ratio, 0.5), 2.0) / 5)) # to 5 s: it is an estimate
    if 'fcs_time' in out and 'dev_time' in out:
        out['drop_time'] = out['fcs_time'] + out['dev_time']
    out.pop('dtr_min', None) # the drop window was chosen for the plan's batch size: the general one applies
    out.pop('dtr_max', None)
    out['weight_g'] = float(weight_g)
    out['scaled_from_g'] = float(base)
    return out


def at_level(plan:dict[str, Any], level:int|None) -> dict[str, Any]:
    """The plan for another roast level to drop at than its own (the target chosen in the roast setup): a copy with that
    level, and the plan's level named as the other one in its cues and actions ('Drop at City' becomes 'Drop at City+').
    'level_from' names the plan's own level. The plan itself if the level is its own, none is chosen, or the plan names
    no level (it then says nothing that a level chosen would change)."""
    if level is None or not 0 <= level < len(ROAST_LEVELS) or plan.get('level') in {None, level}:
        return plan
    out = dict(plan, level=level)
    if 'level' in plan:
        own, new = ROAST_LEVELS[plan['level']], ROAST_LEVELS[level]
        # the level's name as a whole: 'City' is not the City in 'Full City' or 'City+'
        pattern = re.compile(r'(?<![\w+])' + re.escape(own) + r'(?![\w+])' if own[-1] != '+' else r'(?<![\w+])' + re.escape(own) + r'(?!\w)')
        if own == 'City':
            pattern = re.compile(r'(?<!Full )(?<![\w+])City(?![\w+])')
        if 'cues' in plan:
            out['cues'] = {phase: pattern.sub(new, cue) for phase, cue in plan['cues'].items()}
        if 'actions' in plan:
            out['actions'] = [dict(action, do=pattern.sub(new, action['do'])[:ACTION_MAX]) for action in plan['actions']]
        out['level_from'] = own
    return out


def summary(plan:dict[str, Any]) -> str:
    """The plan on one line: 'DRY 5:45 · FC 8:45 · drop 11:00 · City'."""
    parts = [f'{label} {mmss(plan[key])}' for label, key in (('DRY', 'dry_time'), ('FC', 'fcs_time'), ('drop', 'drop_time')) if key in plan]
    if 'level' in plan:
        parts.append(ROAST_LEVELS[plan['level']])
    return ' · '.join(parts)


def describe(plan:dict[str, Any]) -> list[str]:
    """The plan in full, a line each for what it is, its targets and the cue of each phase (roast setup)."""
    lines = []
    if plan.get('about'):
        lines.append(plan['about'])
    targets = []
    if 'weight_g' in plan:
        targets.append(f"{plan['weight_g']:.0f} g" + (f" (times moved from the plan's {plan['scaled_from_g']:.0f} g)" if 'scaled_from_g' in plan else ''))
    if 'charge_et' in plan:
        targets.append(f"charge at ET {plan['charge_et']:.0f}")
    if 'dry_time' in plan:
        targets.append(f"DRY END {mmss(plan['dry_time'])}")
    if 'fcs_time' in plan:
        targets.append(f"first crack {mmss(plan['fcs_time'])}" + (f" (BT ~{plan['fcs_bt']:.0f})" if 'fcs_bt' in plan else ''))
    if 'dev_time' in plan:
        targets.append(f"development {mmss(plan['dev_time'])}")
    if 'drop_time' in plan:
        targets.append(f"DROP {mmss(plan['drop_time'])}")
    if 'level' in plan:
        targets.append(f"at {ROAST_LEVELS[plan['level']]}" + (f" (chosen; the plan has {plan['level_from']})" if plan.get('level_from') else ''))
    if targets:
        lines.append('Plan: ' + ' · '.join(targets))
    for phase in PHASES:
        cue = plan.get('cues', {}).get(phase)
        if cue:
            lines.append(f'{phase.capitalize()}: {cue}')
    if plan.get('actions'):
        lines.append('Actions: ' + '; '.join(f"{action['at']}: {action['do']}" for action in plan['actions']))
    if plan.get('lessons'):
        last = plan['lessons'][-1]
        when = ', '.join(part for part in (last['roast'], last['date']) if part)
        lines.append('Last time' + (f' ({when})' if when else '') + f": {last['text']}")
    return lines


def note(plan:dict[str, Any]) -> str:
    """The plan as one line for a roast's notes: its targets and the cue of each phase, without what it is and what
    was learned before."""
    trimmed = {key: value for key, value in plan.items() if key not in {'about', 'lessons'}}
    return ' | '.join(describe(trimmed))


def outcome(plan:dict[str, Any], result:dict[str, Any]) -> str:
    """What came of a roast, next to what its plan had, as the text of a lesson. result: 'weight_in_g', 'dry_time',
    'fcs_time', 'fcs_bt', 'drop_time', 'drop_bt', 'dev_time', 'dtr_pct', 'loss_pct' (each may be missing or None)."""
    def planned(key:str) -> str:
        return f' (plan {mmss(plan[key])})' if key in plan else ''
    def has(key:str) -> bool:
        return isinstance(result.get(key), (int, float)) and not isinstance(result.get(key), bool)
    parts = []
    if has('weight_in_g') and result['weight_in_g'] > 0:
        parts.append(f"{result['weight_in_g']:.0f} g")
    if has('dry_time'):
        parts.append(f"DRY END {mmss(result['dry_time'])}{planned('dry_time')}")
    if has('fcs_time'):
        parts.append(f"first crack {mmss(result['fcs_time'])}" + (f" at BT {result['fcs_bt']:.0f}" if has('fcs_bt') else '') + planned('fcs_time'))
    if has('dev_time'):
        parts.append(f"development {mmss(result['dev_time'])}" + (f", {result['dtr_pct']:.0f} %" if has('dtr_pct') else '') + planned('dev_time'))
    if has('drop_time'):
        level = f", at {ROAST_LEVELS[plan['level']]}" if 'level' in plan else ''
        aimed = f" (plan {mmss(plan['drop_time'])}{level})" if 'drop_time' in plan else (f' (plan{level[1:]})' if level else '')
        parts.append(f"DROP {mmss(result['drop_time'])}" + (f" at BT {result['drop_bt']:.0f}" if has('drop_bt') else '') + aimed)
    if has('loss_pct'):
        parts.append(f"loss {result['loss_pct']:.1f} %")
    return ' · '.join(parts)


def save_lesson(path:str, bean:str, lesson:dict[str, str], known_as:str = '') -> bool:
    """Adds a lesson to the plan of a bean in the plans file; False if the file has no plan for the bean or cannot be
    written. A lesson the app wrote for the same roast before is replaced (a roast weighed again), also one it wrote
    under the name the roast was known as before it had its batch number. The file is written whole to a new file
    that then takes its place."""
    entry = {key: text(lesson.get(key), limit) for key, limit in (('date', 10), ('roast', 40), ('text', LESSON_MAX), ('source', 10))}
    if not entry['text']:
        return False
    with _write_lock:
        try:
            with open(path, encoding='utf-8-sig') as f:
                data = json.load(f)
            rows = data.get('plans') if isinstance(data, dict) else data
            for raw in rows if isinstance(rows, list) else []:
                if isinstance(raw, dict) and normalize_bean(text(raw.get('bean'), BEAN_MAX)) == normalize_bean(bean) and normalize_bean(bean):
                    before = raw.get('lessons')
                    kept = [item for item in (before if isinstance(before, list) else [])
                        if not (isinstance(item, dict) and entry['source'] == 'app' and item.get('source') == 'app'
                            and item.get('roast') in {entry['roast'], known_as or entry['roast']})]
                    raw['lessons'] = [*kept, {key: value for key, value in entry.items() if value}][-LESSONS_MAX:]
                    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or '.', prefix='.bean-plans-', suffix='.tmp')
                    try:
                        with os.fdopen(fd, 'w', encoding='utf-8') as f:
                            json.dump(data, f, indent=2, ensure_ascii=False)
                            f.write('\n')
                        os.replace(tmp, path)
                    finally:
                        if os.path.exists(tmp):
                            os.remove(tmp)
                    return True
        except Exception as e: # pylint: disable=broad-except
            _log.info('lesson not saved (%s): %s', path, e)
    return False


def default_path(history_folder:str) -> str:
    from PyQt6.QtCore import QSettings # pylint: disable=import-outside-toplevel
    stored = str(QSettings().value('RoastAssist/beanPlans', '', type=str) or '')
    if stored:
        return stored
    folder = history_folder if history_folder and os.path.isdir(history_folder) else os.path.expanduser('~')
    return os.path.join(folder, FILE_NAME)


class BeanPlans:
    """The plans of a file, by bean. for_bean() and beans() answer from memory; refresh() reads the file if it changed."""

    def __init__(self, path:str) -> None:
        self.path = path
        self.lock = threading.Lock()
        self.plans:dict[str, dict[str, Any]] = {} # normalized bean name -> plan
        self.key:tuple[int, int]|None = None # size and modification time of the file as read

    def refresh(self) -> None:
        with self.lock:
            try:
                st = os.stat(self.path)
                key:tuple[int, int]|None = (st.st_size, st.st_mtime_ns)
            except OSError:
                key = None
            if key == self.key:
                return
            plans:dict[str, dict[str, Any]] = {}
            if key is not None and key[0] <= MAX_BYTES:
                try:
                    with open(self.path, encoding='utf-8-sig') as f: # an editor may have put a byte order mark first
                        data = json.load(f)
                    rows = data.get('plans') if isinstance(data, dict) else data
                    for raw in rows if isinstance(rows, list) else []:
                        plan = clean(raw) if isinstance(raw, dict) else None
                        if plan is not None:
                            plans.setdefault(normalize_bean(plan['bean']), plan) # the first plan of a bean counts
                except Exception as e: # pylint: disable=broad-except
                    _log.info('bean plans not read (%s): %s', self.path, e)
            self.plans = plans
            self.key = key

    def beans(self) -> list[str]:
        return [plan['bean'] for plan in self.plans.values()]

    def for_bean(self, bean:str) -> dict[str, Any]|None:
        return self.plans.get(normalize_bean(bean)) if bean else None
