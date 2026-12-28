"""Of a long warm-up before CHARGE only the last minutes are written into a roast's file (artisanlib/warmup.py)."""

from typing import Any

from artisanlib.warmup import NOTE_TAG, cut_index, mmss, note, trim


def profile(warmup_s:float, roast_s:float = 600.0, interval:float = 2.0) -> dict[str, Any]:
    """A recording with this much time before CHARGE: an event at the start, one before CHARGE in what is kept, one in
    the roast, and DRY END, first crack and DROP marked."""
    count = int((warmup_s + roast_s) / interval) + 1
    timex = [1.5 + i * interval for i in range(count)]
    charge = int(warmup_s / interval)
    def at(seconds:float) -> int:
        return charge + int(seconds / interval)
    return {
        'timex': timex, 'temp1': [150.0 + i * 0.01 for i in range(count)], 'temp2': [100.0 + i * 0.02 for i in range(count)],
        'extratimex': [list(timex), list(timex)], 'extratemp1': [[1.0] * count, [2.0] * count], 'extratemp2': [[3.0] * count, [4.0] * count],
        'timeindex': [charge, at(300), at(450), 0, 0, 0, at(590), 0],
        'specialevents': [0, max(0, charge - 5), at(200)], 'specialeventstype': [2, 0, 1], 'specialeventsvalue': [4.0, 13.0, 4.0],
        'specialeventsStrings': ['at start: elements L+C+R on', '120Hz', '30Hz'],
        'roastingnotes': 'a note'}


def after_charge(p:dict[str, Any], index:int) -> float:
    return float(p['timex'][index] - p['timex'][p['timeindex'][0]])


def test_an_hour_of_warm_up_is_two_minutes_in_the_file() -> None:
    p = profile(3600.0)
    before = profile(3600.0)
    left_out = trim(p)
    assert left_out == (3600 - 120) // 2
    assert after_charge(p, 0) == -120.0
    for key in ('timex', 'temp1', 'temp2'):
        assert len(p[key]) == len(before[key]) - left_out
        assert p[key] == before[key][left_out:]
    for key in ('extratimex', 'extratemp1', 'extratemp2'):
        assert [len(x) for x in p[key]] == [len(p['timex'])] * 2


def test_the_roast_is_as_it_was() -> None:
    p = profile(3600.0)
    before = profile(3600.0)
    trim(p)
    for slot in (1, 2, 6): # DRY END, first crack, DROP: at the same time after CHARGE, with the same readings
        assert after_charge(p, p['timeindex'][slot]) == after_charge(before, before['timeindex'][slot])
        assert p['temp2'][p['timeindex'][slot]] == before['temp2'][before['timeindex'][slot]]
    assert p['timeindex'][3:6] == [0, 0, 0] and p['timeindex'][7] == 0 # marks not made stay not made
    assert p['temp1'][p['timeindex'][0]] == before['temp1'][before['timeindex'][0]]
    # the events of the roast and of the warm-up that is kept are at their moments
    for n in (1, 2):
        assert after_charge(p, p['specialevents'][n]) == after_charge(before, before['specialevents'][n])


def test_what_happened_before_is_kept_at_the_first_reading() -> None:
    p = profile(3600.0)
    trim(p)
    assert p['specialevents'][0] == 0
    assert len(p['specialevents']) == len(p['specialeventstype']) == len(p['specialeventsStrings']) == 3


def test_the_notes_say_how_long_it_was() -> None:
    p = profile(3600.0)
    trim(p)
    lines = p['roastingnotes'].split('\n')
    assert lines[0] == 'a note'
    assert lines[1].startswith(f'{NOTE_TAG} 1:00:00 before CHARGE, not roast time (the last 2:00 are kept) · at CHARGE: ET ')
    again = dict(p)
    assert trim(again) == 0 # written again (the file loaded and saved): nothing more to leave out, no second line
    assert again['roastingnotes'].count(NOTE_TAG) == 1


def test_the_roasts_own_lists_are_not_changed() -> None:
    p = profile(900.0)
    own = {key: p[key] for key in ('timex', 'temp1', 'temp2', 'timeindex', 'specialevents', 'extratimex')}
    lengths = {key: len(value) for key, value in own.items()}
    first_index = list(p['timeindex'])
    trim(p)
    assert {key: len(value) for key, value in own.items()} == lengths
    assert own['timeindex'] == first_index
    assert p['timex'] is not own['timex']


def test_a_short_warm_up_is_left_alone() -> None:
    for warmup_s in (0.0, 14.0, 120.0):
        p = profile(warmup_s)
        before = profile(warmup_s)
        assert trim(p) == 0
        assert p == before


def test_a_recording_without_charge_is_left_alone() -> None:
    p = profile(3600.0)
    p['timeindex'][0] = -1
    before = {key: (list(value) if isinstance(value, list) else value) for key, value in p.items()}
    assert trim(p) == 0
    assert p == before


def test_lists_that_do_not_match_are_left_alone() -> None:
    p = profile(3600.0)
    p['temp2'] = p['temp2'][:-3]
    assert trim(p) == 0
    q = profile(3600.0)
    q['extratemp1'][1] = q['extratemp1'][1][:-1]
    assert trim(q) == 0


def test_cut_index_and_words() -> None:
    timex = [float(i) for i in range(0, 1000, 2)]
    assert cut_index(timex, 300, 120.0) == 240
    assert cut_index(timex, 30, 120.0) == 0
    assert cut_index(timex, -1, 120.0) == 0
    assert cut_index(timex, 0, 120.0) == 0
    assert mmss(125) == '2:05' and mmss(3725) == '1:02:05'
    assert note(600.0, 120.0, 195.4, -1) == f'{NOTE_TAG} 10:00 before CHARGE, not roast time (the last 2:00 are kept) · at CHARGE: ET 195'
