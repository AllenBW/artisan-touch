"""Tests for artisanlib/bean_plans.py: reading roast plans per bean."""

import json
from pathlib import Path

import pytest

from artisanlib.bean_plans import (BeanPlans, CUE_MAX, at_level, clean, describe, level_index, next_action, note, outcome, parse_at, save_lesson,
    scaled, seconds, summary, time_to)

PLAN = {
    'bean': 'Honduras  Pacavita Washed',
    'about': 'Washed, 1400-1700 m',
    'weight_g': 1200,
    'reference': '160 India Natural 26-10-24_2055 1028',
    'charge_et': 195,
    'dry_time': '5:45',
    'fcs_time': 525,
    'fcs_bt': 188,
    'dev_time': '2:15',
    'level': 'city',
    'cues': {'drying': 'Keep all three elements on.', 'cooling': 'not a phase', 'maillard': 'x' * 200},
}


def test_seconds() -> None:
    assert seconds('5:45') == 345
    assert seconds(' 12:05 ') == 725
    assert seconds(90) == 90
    assert seconds(90.5) == 90.5
    for bad in ('5:75', '5', 'soon', '', None, True, 0, -5, 3600, [345]):
        assert seconds(bad) is None


def test_level_index() -> None:
    assert level_index('City') == 1
    assert level_index(' full  city ') == 3
    assert level_index(2) == 2
    for bad in ('Vienna', 4, -1, True, None, 1.0):
        assert level_index(bad) is None


def test_clean() -> None:
    plan = clean(PLAN)
    assert plan is not None
    assert plan['bean'] == 'Honduras Pacavita Washed'
    assert plan['dry_time'] == 345
    assert plan['fcs_time'] == 525
    assert plan['dev_time'] == 135
    assert plan['drop_time'] == 660
    assert plan['level'] == 1
    assert plan['charge_et'] == 195
    assert plan['cues'] == {'drying': 'Keep all three elements on.', 'maillard': 'x' * CUE_MAX}
    assert summary(plan) == 'DRY 5:45 · FC 8:45 · drop 11:00 · City'
    lines = describe(plan)
    assert lines[0] == 'Washed, 1400-1700 m'
    assert lines[1] == ('Plan: 1200 g · charge at ET 195 · DRY END 5:45 · first crack 8:45 (BT ~188) · development 2:15'
        ' · DROP 11:00 · at City')
    assert lines[2] == 'Drying: Keep all three elements on.'


def test_clean_drops_what_is_not_plausible() -> None:
    assert clean({'about': 'no bean'}) is None
    assert clean({'bean': '   '}) is None
    plan = clean({'bean': 'B', 'charge_et': 'hot', 'fcs_bt': 5000, 'weight_g': True, 'dry_time': '99:99', 'level': 'Burnt',
        'cues': ['drying'], 'dtr_min': 25, 'dtr_max': 20, 'about': 5})
    assert plan == {'bean': 'B'}
    assert summary(plan) == ''
    assert not describe(plan)
    # the drop window needs both ends, in order
    assert 'dtr_min' not in (clean({'bean': 'B', 'dtr_min': 18}) or {})
    assert clean({'bean': 'B', 'dtr_min': 18, 'dtr_max': 22}) == {'bean': 'B', 'dtr_min': 18.0, 'dtr_max': 22.0}


def test_plans_file(tmp_path:Path) -> None:
    path = tmp_path / 'bean-plans.json'
    plans = BeanPlans(str(path))
    plans.refresh() # no file: no plans
    assert plans.beans() == []
    assert plans.for_bean('Honduras Pacavita Washed') is None
    # with a byte order mark, as an editor on Windows may write it; the first plan of a bean counts
    path.write_text(json.dumps({'plans': [PLAN, {'bean': 'honduras pacavita washed', 'level': 'Full City'}, 'junk', {'bean': 'Other'}]}),
        encoding='utf-8-sig')
    assert plans.for_bean('Honduras Pacavita Washed') is None # not read until asked to
    plans.refresh()
    assert plans.beans() == ['Honduras Pacavita Washed', 'Other']
    found = plans.for_bean('  honduras pacavita   WASHED ')
    assert found is not None
    assert found['level'] == 1
    assert plans.for_bean('') is None
    assert plans.for_bean('India Natural') is None
    # a file that is not JSON leaves no plans, and does not raise
    path.write_text('{"plans": [', encoding='utf-8')
    plans.refresh()
    assert plans.beans() == []
    # a bare list of plans is read too
    path.write_text(json.dumps([{'bean': 'Listed', 'dev_time': '2:00'}]), encoding='utf-8')
    plans.refresh()
    assert plans.for_bean('listed') == {'bean': 'Listed', 'dev_time': 120.0}
    path.unlink()
    plans.refresh()
    assert plans.beans() == []


def test_scaled_to_another_batch_size() -> None:
    plan = clean({**PLAN, 'dtr_min': 15, 'dtr_max': 20})
    assert plan is not None
    # about the plan's batch size, no batch size set, or a plan without one: the plan as written
    assert scaled(plan, 1200) is plan
    assert scaled(plan, 1300) is plan
    assert scaled(plan, 0) is plan
    no_size = clean({'bean': 'B', 'dry_time': '5:00'})
    assert no_size is not None
    assert scaled(no_size, 1800) is no_size
    # by the roast history: the ratio of the median times of the two batch sizes
    history = {1200.0: {'roasts': 45, 'dry_time': 307.0, 'fcs_time': 534.0}, 1800.0: {'roasts': 7, 'dry_time': 434.0, 'fcs_time': 774.0}}
    big = scaled(plan, 1800, lambda w: history[w])
    assert big is not plan
    assert big['weight_g'] == 1800
    assert big['scaled_from_g'] == 1200
    assert big['dry_time'] == 490 # 345 s * 434 / 307, to 5 s
    assert big['fcs_time'] == 760 # 525 s * 774 / 534, to 5 s
    assert big['dev_time'] == 135 # the development time is kept
    assert big['drop_time'] == 895
    assert 'dtr_min' not in big and 'dtr_max' not in big # the drop window was for the plan's batch size
    assert plan['dry_time'] == 345 and 'dtr_min' in plan # the plan itself is untouched
    assert summary(big) == 'DRY 8:10 · FC 12:40 · drop 14:55 · City'
    assert describe(big)[1].startswith("Plan: 1800 g (times moved from the plan's 1200 g) · charge at ET 195 · DRY END 8:10")
    # too few roasts of one of the sizes, or no history: a power of the weight ratio
    few = scaled(plan, 1800, lambda w: {**history[w], 'roasts': 3})
    assert few['fcs_time'] == scaled(plan, 1800)['fcs_time'] == 655 # 525 s * 1.5 ** 0.55, to 5 s
    assert scaled(plan, 875)['fcs_time'] == 440
    # an absurd ratio from the history is held to between half and double
    assert scaled(plan, 1800, lambda w: {'roasts': 9, 'dry_time': 3000.0 if w == 1800 else 10.0, 'fcs_time': None})['dry_time'] == 690


def test_lessons_and_the_note_for_a_roast() -> None:
    plan = clean({**PLAN, 'lessons': [{'date': '2026-01-01', 'roast': '#6', 'text': 'An older one.'}, 'junk', {'text': '  '},
        {'date': '2026-01-02', 'roast': '#7', 'text': 'It ran   fast. ' + 'x' * 1000}]})
    assert plan is not None
    assert [lesson['roast'] for lesson in plan['lessons']] == ['#6', '#7']
    assert len(plan['lessons'][1]['text']) == 400
    assert plan['lessons'][1]['text'].startswith('It ran fast. x')
    # the roast setup shows the last lesson; a roast's notes get the targets and cues only
    assert describe(plan)[-1].startswith('Last time (#7, 2026-01-02): It ran fast.')
    line = note(plan)
    assert line.startswith('Plan: 1200 g · charge at ET 195 · DRY END 5:45')
    assert 'Drying: Keep all three elements on.' in line
    assert 'Last time' not in line and 'Washed, 1400-1700 m' not in line
    assert '\n' not in line
    # scaled to another batch size, the note says so
    assert "(times moved from the plan's 1200 g)" in note(scaled(plan, 1800))
    assert 'lessons' not in (clean({'bean': 'B', 'lessons': 'none'}) or {})
    assert note({'bean': 'B'}) == ''


def test_actions() -> None:
    assert parse_at('BT 175') == {'kind': 'bt', 'value': 175.0, 'at': 'BT 175'}
    assert parse_at(' et160.5 ') == {'kind': 'et', 'value': 160.5, 'at': 'ET 160.5'}
    assert parse_at('8:30') == {'kind': 'time', 'value': 510.0, 'at': '8:30'}
    assert parse_at('Dry End') == {'kind': 'mark', 'mark': 'dry', 'offset': 0.0, 'at': 'DRY END'}
    assert parse_at('first crack + 0:30') == {'kind': 'mark', 'mark': 'fcs', 'offset': 30.0, 'at': 'first crack + 0:30'}
    for bad in ('soon', 'BT hot', 'BT 5', 'second crack', '', None, 175, 'first crack + soon'):
        assert parse_at(bad) is None, bad
    plan = clean({'bean': 'B', 'actions': [{'at': 'BT 175', 'do': 'Right element off'}, {'at': 'first crack', 'do': 'Center off, fan 120'},
        {'at': 'whenever', 'do': 'x'}, {'at': 'BT 150'}, 'junk', {'at': '9:00', 'do': 'y' * 100}]})
    assert plan is not None
    assert [(a['at'], a['do']) for a in plan['actions']] == [('BT 175', 'Right element off'), ('first crack', 'Center off, fan 120'), ('9:00', 'y' * 34)]
    assert describe(plan) == ['Actions: BT 175: Right element off; first crack: Center off, fan 120; 9:00: ' + 'y' * 34]
    assert 'Actions: BT 175: Right element off' in note(plan)
    actions = plan['actions'][:2]
    reached:dict[int, float] = {}
    def at(t:float, bt:float, ror:float|None, fcs:float|None = None) -> tuple[str, str, float|None]|None:
        state = next_action(actions, t, bt, 150.0, ror, {'dry': 344.0, 'fcs': fcs}, reached)
        return (state[0], state[1]['do'], state[2]) if state is not None else None
    # the probe still shows the empty drum: a BT of 240 a minute in is not 'BT 175 reached'
    assert at(60, 240, None) == ('next', 'Right element off', None)
    assert at(300, 140, 10) == ('next', 'Right element off', 210.0)
    assert at(480, 170, 10) == ('next', 'Right element off', 30.0)
    assert at(480, 170, 0.2) == ('next', 'Right element off', None) # no countdown from a stalled rise
    assert at(510, 175, 10) == ('now', 'Right element off', 0.0)
    assert at(540, 173, 10) == ('now', 'Right element off', 0.0) # it stays due though BT dipped under 175 again
    assert at(570, 181, 9) == ('next', 'Center off, fan 120', None) # first crack is not marked: no countdown
    assert at(615, 188, 9, fcs=612.0) == ('now', 'Center off, fan 120', 0.0)
    assert at(670, 195, 9, fcs=612.0) is None # nothing left to do
    assert reached == {0: 510, 1: 615}
    # an action after a mark counts down once the mark is there; one at a time after CHARGE always
    later = clean({'bean': 'B', 'actions': [{'at': 'first crack + 1:00', 'do': 'Fan 120'}, {'at': '12:00', 'do': 'Drum 50'}]})
    assert later is not None
    assert next_action(later['actions'], 630, 190, 150, 9, {'dry': 344.0, 'fcs': 612.0}, {}) == ('next', later['actions'][0], 42.0)
    assert next_action(later['actions'], 630, 190, 150, 9, {'dry': 344.0, 'fcs': None}, {}) == ('next', later['actions'][0], None)
    assert next_action(later['actions'][1:], 630, 190, 150, 9, {}, {}) == ('next', later['actions'][1], 90.0)


def test_outcome_and_saving_lessons(tmp_path:Path) -> None:
    plan = clean({**PLAN, 'weight_g': 1800, 'dry_time': '5:45', 'fcs_time': '10:15'})
    assert plan is not None
    result = {'weight_in_g': 1800.0, 'dry_time': 344.0, 'fcs_time': 612.0, 'fcs_bt': 188.0, 'dev_time': 90.0, 'dtr_pct': 12.8,
        'drop_time': 702.0, 'drop_bt': 204.0, 'loss_pct': 12.83}
    assert outcome(plan, result) == ('1800 g · DRY END 5:44 (plan 5:45) · first crack 10:12 at BT 188 (plan 10:15) · development 1:30, 13 % '
        '(plan 2:15) · DROP 11:42 at BT 204 (plan 12:30, at City) · loss 12.8 %')
    assert outcome({'bean': 'B'}, {'drop_time': 702.0, 'fcs_time': None, 'loss_pct': None}) == 'DROP 11:42'
    assert outcome({'bean': 'B', 'level': 1}, {'drop_time': 702.0}) == 'DROP 11:42 (plan at City)'
    assert outcome(plan, {}) == ''
    path = tmp_path / 'bean-plans.json'
    path.write_text(json.dumps({'plans': [PLAN, {'bean': 'Other', 'lessons': [{'text': 'kept'}]}]}), encoding='utf-8-sig')
    assert save_lesson(str(path), 'honduras pacavita  washed', {'date': '2026-12-03', 'roast': 'First roast', 'text': 'first', 'source': 'app'})
    assert save_lesson(str(path), 'Honduras Pacavita Washed', {'date': '2026-12-03', 'roast': '', 'text': 'by hand ' + 'x' * 1000, 'source': 'agent'})
    # weighed, and with its batch number now: the app's line for the roast takes the place of its earlier one
    assert save_lesson(str(path), 'Honduras Pacavita Washed', {'date': '2026-12-03', 'roast': '#162', 'text': 'second', 'source': 'app'},
        known_as='First roast')
    assert save_lesson(str(path), 'Honduras Pacavita Washed', {'date': '2026-12-03', 'roast': '#162', 'text': 'third', 'source': 'app'})
    plans = BeanPlans(str(path))
    plans.refresh()
    lessons = (plans.for_bean('Honduras Pacavita Washed') or {})['lessons']
    assert [(lesson.get('source'), lesson['roast'], lesson['text'][:8]) for lesson in lessons] == [('agent', '', 'by hand '), ('app', '#162', 'third')]
    assert len(lessons[0]['text']) == 400
    assert (plans.for_bean('Other') or {})['lessons'] == [{'date': '', 'roast': '', 'text': 'kept'}] # the other plan is untouched
    assert (plans.for_bean('Honduras Pacavita Washed') or {})['dry_time'] == 345 # and so is the rest of this one
    assert not save_lesson(str(path), 'No Such Bean', {'text': 'x'})
    assert not save_lesson(str(path), 'Other', {'text': '   '})
    assert not save_lesson(str(tmp_path / 'missing.json'), 'Other', {'text': 'x'})
    assert not [p for p in tmp_path.iterdir() if p.suffix == '.tmp']


def test_time_to_a_temperature() -> None:
    # ET from 150 at 12 degrees a minute, a reading every 2 s: 195 is 45 degrees away
    times = [2.0 * i for i in range(61)]
    rate, left = time_to(times, [150 + 0.4 * i for i in range(61)], 195 + 24)
    assert rate is not None and left is not None and abs(rate - 12) < 0.01 and abs(left - 225) < 0.5
    # a heater that cycles (two degrees up and down on the way) does not throw the line through the readings
    rate, left = time_to(times, [150 + 0.4 * i + (2 if i % 10 < 5 else 0) for i in range(61)], 219)
    assert rate is not None and left is not None and 10 < rate < 14 and 180 < left < 280
    # only the last minute and a half counts: flat before, rising now
    rate, _ = time_to([2.0 * i for i in range(200)], [100.0] * 150 + [100 + 0.5 * i for i in range(50)], 300)
    assert rate is not None and rate > 13
    # at the target, falling, or hardly rising: a rate, and no time
    assert time_to(times, [200 + 0.4 * i for i in range(61)], 195)[1] is None
    assert time_to(times, [200 - 0.4 * i for i in range(61)], 250)[1] is None
    slow_rate, slow_time = time_to(times, [150 + 0.005 * i for i in range(61)], 195)
    assert slow_rate == pytest.approx(0.15) and slow_time is None
    # too little to tell: few readings, a short span, readings that are missing
    assert time_to([0.0, 2.0, 4.0], [150.0, 151.0, 152.0], 195) == (None, None)
    assert time_to([float(i) for i in range(20)], [150.0 + i for i in range(20)], 195) == (None, None)
    assert time_to(times, [-1] * 61, 195) == (None, None)
    assert time_to(times, [None] * 61, 195) == (None, None)
    assert time_to([], [], 195) == (None, None)


def test_at_the_level_chosen() -> None:
    plan = clean({**PLAN, 'cues': {'development': 'Drop at City, near 2:15. Not Full City.'}, 'actions': [{'at': 'first crack + 2:00', 'do': 'Drop at City'}]})
    assert plan is not None
    assert at_level(plan, None) is plan
    assert at_level(plan, 1) is plan # its own level
    assert at_level(plan, 9) is plan
    plus = at_level(plan, 2)
    assert plus['level'] == 2 and plus['level_from'] == 'City'
    assert plus['cues']['development'] == 'Drop at City+, near 2:15. Not Full City.' # 'City' as a whole, not the one in 'Full City'
    assert plus['actions'][0]['do'] == 'Drop at City+'
    assert plan['cues']['development'].startswith('Drop at City,') and plan['level'] == 1 # the plan itself is untouched
    assert summary(plus).endswith('City+')
    assert describe(plus)[1].endswith('at City+ (chosen; the plan has City)')
    # a plan that names no level says nothing a level chosen would change
    no_level = clean({'bean': 'B', 'actions': [{'at': 'BT 300', 'do': 'Fan to 60'}]})
    assert no_level is not None
    assert at_level(no_level, 2) is no_level
