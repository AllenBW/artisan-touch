"""Tests for artisanlib/roast_cues.py: the background roast's moves as cues, merged with a plan's actions."""

from typing import Any

from artisanlib.bean_plans import clean, next_action
from artisanlib.roast_cues import (background_cues, controls_of, describe, elements_of, merged, sets_of, settled, tags, time_on, urgency,
    when_tag, with_targets)

# a roast of 12 minutes sampled every 2 s: CHARGE at 10 s, DRY END 5:44, first crack 10:12, DROP 11:42
TIMEX = [float(t) for t in range(0, 760, 2)]
CHARGE = 5 # index of CHARGE (10 s)


def bt_at(t:float) -> float:
    """BT at t seconds after CHARGE: down to 90 at 1:30, then up 10 a minute."""
    return 230.0 - t * (140 / 90) if t < 90 else 90.0 + (t - 90) * 10 / 60


BT = [float(round(bt_at(max(0.0, t - 10)))) for t in TIMEX] # whole degrees, as the roaster's probe reads
TIMEINDEX = [CHARGE, 5 + 172, 5 + 306, 0, 0, 0, 5 + 351, 0]
CONTROLS = {0: 'fan', 1: 'drum'}
ELEMENTS_TYPE = 2


def events(*moves:tuple[float, int, float, str]) -> tuple[list[int], list[int], list[float], list[str]]:
    """Artisan's four event lists from (seconds after CHARGE, event type, slider value, description)."""
    return ([CHARGE + int(t // 2) for t, _, _, _ in moves], [etype for _, etype, _, _ in moves],
        [value / 10 + 1 for _, _, value, _ in moves], [text for _, _, _, text in moves])


def cues_of(*moves:tuple[float, int, float, str]) -> list[dict[str, Any]]:
    return background_cues(TIMEX, BT, TIMEINDEX, *events(*moves), CONTROLS, ELEMENTS_TYPE, '#162')


ROAST_162 = [(4, 0, 120, ''), (4, 1, 50, ''), (20, 0, 30, '30Hz'), (118, 1, 30, '30Hz'), (332, 1, 50, '50Hz'), (364, 1, 30, '30Hz'),
    (440, 0, 120, '120Hz'), (446, 1, 50, '50Hz'), (484, 0, 30, '30Hz'), (486, 1, 25, '25Hz'),
    (634, 2, 20, 'Right off (elements L+C on)'), (634, 2, 10, 'Center off (elements L on)'), (636, 2, -10, 'Left off (all elements off)'),
    (682, 1, 50, '50Hz'), (684, 0, 120, '120Hz'), (694, 1, 25, '25Hz'), (720, 0, 30, 'after the drop')]


def test_words() -> None:
    assert sets_of('Center element off, fan 120') == {'fan': 120}
    assert sets_of('Fan to 60 and Drum 30') == {'fan': 60, 'drum': 30}
    assert sets_of('Right element off') == {}
    assert sets_of('Tap DRY END near BT 146') == {}
    assert elements_of('Center element off, fan 120') == {'center': False}
    assert elements_of('Right off ') == {'right': False}
    assert elements_of('Left on, right off') == {'left': True, 'right': False}
    assert elements_of('All elements off') == {'left': False, 'center': False, 'right': False}
    assert elements_of('Keep all three elements on') == {'left': True, 'center': True, 'right': True}
    assert elements_of('Fan 120') == {}
    assert describe({'fan': 120, 'drum': 50}, {}) == 'Fan 120, drum 50'
    assert describe({}, {'right': False}) == 'Right element off'
    assert describe({'drum': 25}, {'left': False, 'center': False, 'right': False}) == 'Drum 25, all elements off'
    assert describe({}, {'left': False, 'center': False}) == 'Left and center off'
    action = with_targets({'kind': 'mark', 'mark': 'fcs', 'offset': 0.0, 'at': 'first crack', 'do': 'Center element off, fan 120'}, 'plan')
    assert action['sets'] == {'fan': 120} and action['elements'] == {'center': False} and action['from'] == 'plan'
    assert controls_of(action) == {'fan', 'elements'}


def test_background_cues() -> None:
    cues = cues_of(*ROAST_162)
    assert [(c['at'], c['do']) for c in cues] == [
        ('0:20', 'Fan 30'), # before two minutes: at its time
        ('1:58', 'Drum 30'),
        ('BT 130', 'Drum 50'), # then at the bean temperature it was made at
        ('BT 136', 'Drum 30'),
        ('BT 148', 'Fan 120, drum 50'), # six seconds apart: one cue
        ('BT 156', 'Fan 30, drum 25'),
        ('first crack + 0:20', 'All elements off'), # after first crack: as long after it
        ('first crack + 1:10', 'Drum 50, fan 120'),
        ('first crack + 1:20', 'Drum 25'),
    ] # the charge settings (0:04) and what was done after DROP are not cues
    assert all(c['from'] == '#162' for c in cues)
    assert cues[4]['sets'] == {'fan': 120, 'drum': 50} and cues[6]['elements'] == {'left': False, 'center': False, 'right': False}
    # a speed set to what it already was is no move; nor is the marker of a drive switched on (-10)
    assert [c['do'] for c in cues_of((4, 0, 120, ''), (200, 0, 120, ''), (300, 0, -10, ''), (400, 0, 60, ''))] == ['Fan 60']
    # a roast without CHARGE, or without events, has none
    assert background_cues(TIMEX, BT, [-1, 0, 0, 0, 0, 0, 0, 0], *events(*ROAST_162), CONTROLS, ELEMENTS_TYPE, '#1') == []
    assert cues_of() == []
    # without a first crack in the background roast everything after two minutes is by bean temperature
    late = background_cues(TIMEX, BT, [CHARGE, 0, 0, 0, 0, 0, 5 + 351, 0], *events((634, 0, 60, '')), CONTROLS, ELEMENTS_TYPE, '#1')
    assert late[0]['kind'] == 'bt'


def test_the_plan_comes_first() -> None:
    plan = clean({'bean': 'B', 'actions': [{'at': 'BT 175', 'do': 'Right element off'}, {'at': 'first crack', 'do': 'Center element off, fan 120'}]})
    assert plan is not None
    times = [time_on(action, TIMEX, BT, TIMEINDEX) for action in plan['actions']]
    assert times == [598.0, 612.0] # this roast reached BT 175 at 9:58, and its first crack was at 10:12
    todo = merged(plan['actions'], cues_of(*ROAST_162), times)
    assert [(a['at'], a['do'], a['from']) for a in todo] == [
        ('0:20', 'Fan 30', '#162'),
        ('1:58', 'Drum 30', '#162'),
        ('BT 130', 'Drum 50', '#162'),
        ('BT 136', 'Drum 30', '#162'),
        ('BT 148', 'Fan 120, drum 50', '#162'),
        ('BT 156', 'Fan 30, drum 25', '#162'),
        ('BT 175', 'Right element off', 'plan'),
        ('first crack', 'Center element off, fan 120', 'plan'),
        # the plan decides the elements from BT 175 and the fan from first crack: #162's 'all elements off' is gone,
        # and of its 'drum 50, fan 120' the drum is left
        ('first crack + 1:10', 'Drum 50', '#162'),
        ('first crack + 1:20', 'Drum 25', '#162'),
    ]
    # a plan action whose moment in the background roast cannot be told decides its controls for the whole roast
    unknown = merged(plan['actions'][1:], cues_of(*ROAST_162), [None])
    assert all('fan' not in a['sets'] and not a['elements'] for a in unknown if a['from'] != 'plan')
    assert unknown[-1]['from'] == 'plan'
    assert merged([], cues_of(*ROAST_162), []) == cues_of(*ROAST_162) # no plan: the cues as they are
    assert time_on({'kind': 'time', 'value': 90.0}, TIMEX, BT, TIMEINDEX) == 90.0
    assert time_on({'kind': 'mark', 'mark': 'dry', 'offset': 30.0}, TIMEX, BT, TIMEINDEX) == 374.0
    assert time_on({'kind': 'bt', 'value': 400.0}, TIMEX, BT, TIMEINDEX) is None
    assert time_on({'kind': 'mark', 'mark': 'fcs', 'offset': 0.0}, TIMEX, BT, [CHARGE, 0, 0, 0, 0, 0, 0, 0]) is None


def test_settled_and_the_moment_passing() -> None:
    cue = {'sets': {'fan': 120, 'drum': 50}, 'elements': {}}
    assert not settled(cue, {'fan': 120, 'drum': 30}, {})
    assert settled(cue, {'fan': 120, 'drum': 50}, {})
    assert settled({'sets': {}, 'elements': {'right': False}}, {}, {'left': True, 'center': True, 'right': False})
    assert not settled({'sets': {}, 'elements': {'right': False}}, {}, {'left': True, 'center': True, 'right': True})
    assert not settled({'sets': {}, 'elements': {}, 'do': 'Tap DRY END'}, {'fan': 120}, {}) # nothing the app can see
    todo = merged([], cues_of(*ROAST_162), [])[4:6] # 'Fan 120, drum 50' at BT 148, 'Fan 30, drum 25' at BT 156
    state = {'fan': 30, 'drum': 30}
    reached:dict[int, float] = {}
    def at(t:float, bt:float) -> tuple[str, str]|None:
        found = next_action(todo, t, bt, 150.0, 10.0, {}, reached, lambda a: settled(a, state, {}))
        return (found[0], found[1]['do']) if found is not None else None
    assert at(430, 147) == ('next', 'Fan 120, drum 50')
    assert at(440, 148) == ('now', 'Fan 120, drum 50')
    state.update(fan=120)
    assert at(444, 149) == ('now', 'Fan 120, drum 50') # half done is not done
    state.update(drum=50)
    assert at(446, 149) == ('next', 'Fan 30, drum 25') # done: its moment is over before the 45 s are
    state.update(fan=30, drum=25)
    assert at(488, 156) is None # it was so already when its moment came: never said


def test_moves_by_name() -> None:
    # every move has one name, and they come in one order: elements, fan, drum
    assert tags({'do': 'Right element off'}) == ['RIGHT OFF']
    assert tags({'do': 'Fan 120, center element off'}) == ['CENTER OFF', 'FAN 120']
    assert tags({'do': 'drum 40, fan to 60'}) == ['FAN 60', 'DRUM 40']
    assert tags({'do': 'All elements off'}) == ['ALL OFF']
    assert tags({'do': 'Left element on, right off'}) == ['RIGHT OFF', 'LEFT ON']
    assert tags({'do': 'Drop now'}) == ['DROP']
    assert tags({'do': 'Open the  trier and smell the beans, then decide'}) == ['Open the trier and sme']
    # an action of the list carries what it sets: that is what is named
    assert tags(with_targets({'at': 'BT 175', 'do': 'Right element off, drum 45'}, 'plan')) == ['RIGHT OFF', 'DRUM 45']


def test_when_in_short() -> None:
    assert when_tag('first crack + 2:30') == 'FC+2:30'
    assert when_tag('first crack') == 'FC'
    assert when_tag('DRY END + 1:00') == 'DRY+1:00'
    assert when_tag('BT 175') == 'BT 175'
    assert when_tag('8:30') == '8:30'


def test_asked_for_harder_the_longer_it_waits() -> None:
    assert [urgency(age) for age in (0, 19.9, 20, 44, 45, 600)] == [0, 0, 1, 1, 2, 2]
