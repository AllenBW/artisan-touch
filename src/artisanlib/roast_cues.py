#
# ABOUT
# Cues to repeat a roast: what was done with the fan, the drum and the heating elements in the background roast, as
# things to do in this one, each at the moment that corresponds to its moment then. Together with the actions of the
# bean's plan (artisanlib/bean_plans.py) they make one list, in the order they come up: the guide names the next one
# and says NOW at its moment, the control to tap is marked on the panel, and with the automatic mode armed the fan
# and drum changes among them are made by the app.
#
# When a past move is due. Not at its time on the clock: this roast runs a little faster or slower than that one.
#  - after first crack in the background roast: as long after first crack in this one ('first crack + 0:20')
#  - from two minutes after CHARGE: at the bean temperature it was made at ('BT 161'), which a roast reaches once
#  - before that the probe still shows the empty drum and the turning point: at its time after CHARGE ('0:20')
# Moves in the first seconds after CHARGE are the charge settings and are not cued, nor is what was done after DROP.
# Moves within ten seconds of each other are one cue ('Fan 120, drum 50'), as they were one decision.
#
# The plan comes first. Where the plan has an action for the fan, the drum or the elements, the background roast's
# moves of that control are not cued from that action's moment on: the plan was changed to do it differently there.
# Its moment is taken on the background roast's timeline (the time that roast reached BT 175, its first crack).
#
# What an action sets is read from its words: 'Center element off, fan 120' sets the fan to 120 and switches the center
# element off. The fan and the drum can be set by the app; the elements are switched by hand at the roaster.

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
from collections.abc import Mapping, Sequence
from typing import Final, Any

from artisanlib.bean_plans import ACTION_MAX, ACTION_RISE_S, mmss

CHARGE_SETTINGS_S: Final[float] = 15.0 # moves in the first seconds after CHARGE are the charge settings: not cued
TOGETHER_S: Final[float] = 10.0 # moves within this time of each other are one cue
CONTROLS: Final[tuple[str, ...]] = ('fan', 'drum') # what the app can set
ELEMENT_NAMES: Final[tuple[str, ...]] = ('left', 'center', 'right')
URGENT_AFTER: Final[tuple[float, float]] = (20.0, 45.0) # seconds due after which an alert is asked for harder, and hardest
TAG_MAX: Final[int] = 22 # characters of an action's own words, where it has no name
_SET: Final = re.compile(r'\b(fan|drum)\s+(?:to\s+)?(\d{1,3})\b')
_ELEMENT: Final = re.compile(r'\b(left|center|right)\b(?:\s+element)?\s+(on|off)\b')
_ALL_ELEMENTS: Final = re.compile(r'\b(?:all|every)\s+(?:three\s+)?elements?\s+(on|off)\b')


def sets_of(text:str) -> dict[str, int]:
    """What the words of an action set the fan and the drum to: 'Center off, fan 120' -> {'fan': 120}."""
    return {control: int(value) for control, value in _SET.findall(text.lower())}


def elements_of(text:str) -> dict[str, bool]:
    """Which elements the words of an action switch: 'Right element off' -> {'right': False}."""
    lowered = text.lower()
    switched = {name: state == 'on' for name, state in _ELEMENT.findall(lowered)}
    whole = _ALL_ELEMENTS.search(lowered)
    if whole is not None:
        switched.update(dict.fromkeys(ELEMENT_NAMES, whole.group(1) == 'on'))
    return switched


def tags(action:dict[str, Any]) -> list[str]:
    """The moves of an action, each by the one name it has wherever it is shown, in one order: the elements ('RIGHT OFF',
    'CENTER ON', 'ALL OFF' for all three), then 'FAN 120', then 'DRUM 40'; 'DROP' for an action that says to drop and
    sets nothing. An action that is none of these keeps its own words, cut short."""
    do = ' '.join(str(action.get('do', '')).split())
    sets = action['sets'] if 'sets' in action else sets_of(do)
    switched = action['elements'] if 'elements' in action else elements_of(do)
    names:list[str] = []
    for state in (False, True):
        which = [name for name in ELEMENT_NAMES if switched.get(name) is state]
        word = 'ON' if state else 'OFF'
        if len(which) == len(ELEMENT_NAMES):
            names.append(f'ALL {word}')
        else:
            names.extend(f'{name.upper()} {word}' for name in which)
    names.extend(f'{control.upper()} {int(sets[control])}' for control in CONTROLS if control in sets)
    if not names:
        names.append('DROP' if re.search(r'\bdrop\b', do.lower()) else do[:TAG_MAX])
    return names


def when_tag(at:Any) -> str:
    """When an action is due, short and always written the same: 'first crack + 2:30' -> 'FC+2:30', 'DRY END' -> 'DRY',
    'BT 175' and '8:30' as they are."""
    text = ' '.join(str(at).split())
    for long, short in (('first crack', 'FC'), ('dry end', 'DRY')):
        text = re.sub(long, short, text, flags=re.IGNORECASE)
    return re.sub(r'\s*\+\s*', '+', text)


def urgency(age:float) -> int:
    """How hard something the operator has to do is asked for, from how long it has been due (seconds): 0 as it comes
    due, 1 when it has waited URGENT_AFTER[0], 2 (the most) from URGENT_AFTER[1] on. It is asked for until it is done
    or dismissed, and the longer it waits the harder."""
    return sum(1 for after in URGENT_AFTER if age >= after)


def with_targets(action:dict[str, Any], origin:str) -> dict[str, Any]:
    """The action with what it sets ('sets', 'elements') and where it is from ('from': 'plan' or the roast's name)."""
    return {**action, 'sets': sets_of(action['do']), 'elements': elements_of(action['do']), 'from': origin}


def controls_of(action:dict[str, Any]) -> set[str]:
    return set(action.get('sets', {})) | ({'elements'} if action.get('elements') else set())


def background_cues(timex:Sequence[float], bt:Sequence[float], timeindex:Sequence[int], events:Sequence[int], etypes:Sequence[int],
        evalues:Sequence[float], estrings:Sequence[str], controls:dict[int, str], elements_type:int, origin:str) -> list[dict[str, Any]]:
    """The cues of a roast, in the order its moves were made. timex, bt, timeindex: its curve and marks. events (indexes
    into timex), etypes, evalues, estrings: its events as Artisan keeps them. controls: the event type of each of the
    controls ('fan', 'drum'). elements_type: the event type the heating elements are logged with."""
    if len(timeindex) < 7 or timeindex[0] < 0 or timeindex[0] >= len(timex):
        return []
    charge = timex[timeindex[0]]
    def mark(slot:int) -> float|None:
        i = timeindex[slot]
        return timex[i] - charge if 0 < i < len(timex) else None
    fcs, drop = mark(2), mark(6)
    moves:list[tuple[float, int, dict[str, int], dict[str, bool]]] = [] # time after CHARGE, index, what it set
    for n, idx in enumerate(events):
        if not (0 <= idx < len(timex)) or n >= len(etypes) or n >= len(evalues):
            continue
        t = timex[idx] - charge
        if t < 0 or (drop is not None and t >= drop):
            continue
        if etypes[n] in controls:
            value = round((evalues[n] - 1) * 10) # Artisan's internal event value to the slider's
            if value >= 0: # a negative one marks the drive switched on or off, not a speed
                moves.append((t, idx, {controls[etypes[n]]: int(value)}, {}))
        elif etypes[n] == elements_type and n < len(estrings):
            switched = elements_of(estrings[n].split('(')[0]) # 'Right off (elements L+C on)'
            if switched:
                moves.append((t, idx, {}, switched))
    moves.sort(key=lambda move: move[0])
    cues:list[dict[str, Any]] = []
    last:dict[str, int] = {}
    for t, idx, moved, switched in moves:
        sets = {control: value for control, value in moved.items() if last.get(control) != value} # set to what it was: no move
        last.update(sets)
        if t < CHARGE_SETTINGS_S or (not sets and not switched):
            continue
        same_side = fcs is None or not cues or (cues[-1]['bg_time'] >= fcs) == (t >= fcs) # of first crack: they are timed alike
        if cues and t - cues[-1]['bg_time'] <= TOGETHER_S and same_side:
            cues[-1]['sets'].update(sets)
            cues[-1]['elements'].update(switched)
            continue
        if fcs is not None and t >= fcs:
            offset = float(5 * round((t - fcs) / 5))
            when:dict[str, Any] = {'kind': 'mark', 'mark': 'fcs', 'offset': offset, 'at': 'first crack' + (f' + {mmss(offset)}' if offset else '')}
        elif t >= ACTION_RISE_S and 0 <= idx < len(bt) and bt[idx] not in (-1, None):
            when = {'kind': 'bt', 'value': float(bt[idx]), 'at': f'BT {float(bt[idx]):g}'}
        else:
            when = {'kind': 'time', 'value': float(round(t)), 'at': mmss(t)}
        cues.append({**when, 'sets': dict(sets), 'elements': dict(switched), 'from': origin, 'bg_time': t})
    for cue in cues:
        cue['do'] = describe(cue['sets'], cue['elements'])[:ACTION_MAX]
    return cues


def describe(sets:dict[str, int], switched:dict[str, bool]) -> str:
    """What a cue says to do, from what it sets: 'Fan 120, drum 50', 'Right element off', 'All elements off'."""
    parts = [f'{control} {value}' for control, value in sets.items()]
    for state in (False, True):
        names = [name for name in ELEMENT_NAMES if switched.get(name) is state]
        word = 'on' if state else 'off'
        if len(names) == len(ELEMENT_NAMES):
            parts.append(f'all elements {word}')
        elif len(names) == 1:
            parts.append(f'{names[0]} element {word}')
        elif names:
            parts.append(f"{' and '.join(names)} {word}")
    text = ', '.join(parts)
    return text[:1].upper() + text[1:]


def time_on(action:dict[str, Any], timex:Sequence[float], bt:Sequence[float], timeindex:Sequence[int]) -> float|None:
    """When an action would have been due in a roast (seconds after its CHARGE), None if that cannot be told."""
    if len(timeindex) < 7 or timeindex[0] < 0 or timeindex[0] >= len(timex):
        return None
    charge = timex[timeindex[0]]
    if action['kind'] == 'time':
        return float(action['value'])
    if action['kind'] == 'mark':
        i = timeindex[{'dry': 1, 'fcs': 2}.get(action['mark'], 0)]
        if action['mark'] == 'charge':
            return float(action['offset'])
        return timex[i] - charge + action['offset'] if 0 < i < len(timex) else None
    if action['kind'] == 'bt':
        for i in range(timeindex[0], min(len(timex), len(bt))):
            if timex[i] - charge >= ACTION_RISE_S and bt[i] not in (-1, None) and bt[i] >= action['value']:
                return timex[i] - charge
    return None


def merged(plan_actions:Sequence[dict[str, Any]], cues:Sequence[dict[str, Any]], plan_times:Sequence[float|None]) -> list[dict[str, Any]]:
    """The plan's actions and the background roast's cues as one list, in the order they come up. plan_times: when each
    plan action would have been due in the background roast (time_on), None if that cannot be told. A cue loses what
    the plan decides from then on (see ABOUT); one that is left with nothing to do is dropped."""
    planned = [with_targets(action, 'plan') for action in plan_actions]
    since:dict[str, float] = {} # control -> from when (on the background's timeline) the plan decides it
    for action, t in zip(planned, plan_times, strict=True):
        for control in controls_of(action):
            since[control] = min(since.get(control, float('inf')), t if t is not None else 0.0)
    kept:list[tuple[float, dict[str, Any]]] = []
    for cue in cues:
        t = cue['bg_time']
        sets = {control: value for control, value in cue['sets'].items() if t < since.get(control, float('inf'))}
        switched = cue['elements'] if t < since.get('elements', float('inf')) else {}
        if sets or switched:
            kept.append((t, {**cue, 'sets': sets, 'elements': switched, 'do': describe(sets, switched)[:ACTION_MAX]}))
    late = max([t for t, _ in kept] + [t for t in plan_times if t is not None] + [0.0]) + 1
    ordered = kept + [(t if t is not None else late, action) for action, t in zip(planned, plan_times, strict=True)]
    return [action for _, action in sorted(ordered, key=lambda item: item[0])]


def settled(action:dict[str, Any], setpoints:Mapping[str, int|None], elements:Mapping[str, bool]) -> bool:
    """Whether what an action sets is already so: the fan and the drum at its values, the elements in its states. An
    action that sets nothing the app can see ('Tap DRY END') is never settled."""
    if not action.get('sets') and not action.get('elements'):
        return False
    return (all(setpoints.get(control) == value for control, value in action.get('sets', {}).items())
        and all(elements.get(name) is state for name, state in action.get('elements', {}).items()))
