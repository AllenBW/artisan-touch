"""Unit tests for artisanlib.break_confirm: a break of BT is a CHARGE or a DROP only once BT has fallen far enough."""

from artisanlib.break_confirm import CHARGE_FALL, DROP_FALL, BreakConfirm


def run(confirm:BreakConfirm, times:list[float], values:list[float], found_at:int, index:int) -> tuple[int|None, int|None]:
    """Feeds the readings one by one; the break is found (by Artisan) with reading found_at, at index. Returns what was
    confirmed and with which reading."""
    for n in range(found_at, len(times)):
        if n == found_at:
            confirm.propose(index, times[:n + 1], values[:n + 1])
        result = confirm.check(times[n], values[n])
        if result is not None:
            return result, n
    return None, None


def test_a_charge_is_marked_at_its_break() -> None:
    # roast #165: 1800 g into a drum at BT 214
    times = [float(t) for t in range(0, 40, 2)]
    values = [213.0, 214, 214, 214, 213, 208, 200, 191, 181, 172, 162, 154, 146, 139, 133, 127, 122, 118, 113, 109]
    confirm = BreakConfirm(CHARGE_FALL)
    index, at = run(confirm, times, values, 6, 3)
    assert index == 3 # where BT broke, not where it was confirmed
    assert at == 10 and times[10] - times[3] == 14 # confirmed 14 s after it
    assert not confirm.pending() and confirm.dropped == 0


def test_a_door_opened_is_no_charge() -> None:
    # 2026-12-09, 21:56: BT fell from 233 to 201 with an empty drum and came back. It was saved as a roast of 52 s
    times = [float(t) for t in range(0, 44, 2)]
    values = [234.0, 234, 233, 233, 232, 227, 220, 213, 207, 203, 202, 201, 201, 202, 202, 203, 204, 205, 206, 207, 208, 209]
    confirm = BreakConfirm(CHARGE_FALL)
    assert run(confirm, times, values, 6, 3) == (None, None)
    assert not confirm.pending() and confirm.dropped == 1


def test_a_dip_is_no_drop_and_a_drop_is() -> None:
    # the door opened in development: 10 °C down, and back
    times = [float(t) for t in range(0, 30, 2)]
    dip = [200.0, 201, 201, 202, 199, 195, 192, 191, 192, 194, 196, 198, 199, 200, 201]
    confirm = BreakConfirm(DROP_FALL)
    assert run(confirm, times, dip, 5, 3) == (None, None)
    assert confirm.dropped == 1
    # the beans out: 25 °C down 8 s after the break
    drop = [203.0, 204, 204, 204, 199, 193, 186, 179, 172, 165, 158, 151, 145, 139, 133]
    assert run(BreakConfirm(DROP_FALL), times, drop, 5, 3) == (3, 7)


def test_a_slow_fall_runs_out_of_time_and_fahrenheit_needs_more() -> None:
    times = [float(t) for t in range(0, 60, 2)]
    slow = [220.0 - 0.9 * n for n in range(30)] # 27 °C in a minute
    confirm = BreakConfirm(CHARGE_FALL)
    assert run(confirm, times, slow, 4, 2) == (None, None)
    assert confirm.dropped == 1
    # in °F a fall of 60 is 33 °C: no CHARGE; 81 is 45 °C
    confirm = BreakConfirm(CHARGE_FALL)
    confirm.propose(1, [0.0, 2.0], [400.0, 400.0])
    assert confirm.check(4.0, 340.0, 1.8) is None and confirm.pending()
    assert confirm.check(6.0, 319.0, 1.8) == 1


def test_nothing_pending_nothing_confirmed() -> None:
    confirm = BreakConfirm(CHARGE_FALL)
    assert confirm.check(10.0, 100.0) is None
    confirm.propose(0, [], [])
    assert not confirm.pending()
    confirm.propose(1, [0.0, 2.0], [200.0, 199.0])
    confirm.clear()
    assert not confirm.pending()


def test_a_recording_without_a_roast_is_not_listed() -> None:
    from artisanlib.roast_history import RoastHistory, is_roast
    assert is_roast({'drop_time': 752.0, 'weight_out_g': 0})
    assert is_roast({'drop_time': None, 'weight_out_g': 719.0}) # an old roast that lacks its DROP mark
    assert not is_roast({'drop_time': None, 'weight_out_g': 0}) # the roaster heating up, a door taken for a CHARGE
    history = RoastHistory('', None)
    history.entries = {'a': {'path': 'a', 'epoch': 2, 'drop_time': 700.0, 'weight_out_g': 0.0},
        'b': {'path': 'b', 'epoch': 3, 'drop_time': None, 'weight_out_g': 0.0}}
    assert [r['path'] for r in history.roasts()] == ['a']
