"""The cooling fan is asked for before the DROP in every roast (artisanlib/roast_assist.py)."""

import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from typing import Any

from artisanlib.roast_assist import COOLING_ACTION, COOLING_LEAD_S, cooling_place, is_drop_action
from artisanlib.roast_cues import tags, with_targets


def actions(*does:str) -> list[dict[str, Any]]:
    return [with_targets({'at': 'BT 170', 'do': do}, 'plan') for do in does]


def test_before_the_action_that_says_to_drop() -> None:
    todo = actions('Drum 30', 'Right element off', 'Center element off, fan 120', 'Drop now')
    assert cooling_place(todo) == 3


def test_at_the_end_of_a_list_without_a_drop() -> None:
    assert cooling_place(actions('Drum 30', 'Right element off')) == 2
    assert cooling_place([]) == 0


def test_a_plan_with_its_own_cooling_fan_action_decides() -> None:
    assert cooling_place(actions('Right element off', 'Cooling fan on', 'Drop now')) is None


def test_what_says_to_drop() -> None:
    drop, fan, element = actions('Drop now', 'Fan 120', 'Right element off')
    assert is_drop_action(drop)
    assert not is_drop_action(fan)
    assert not is_drop_action(element)
    assert not is_drop_action(COOLING_ACTION)


def test_the_cue_as_the_list_shows_it() -> None:
    assert tags(COOLING_ACTION) == ['COOLING FAN ON']
    assert not COOLING_ACTION['sets'] and not COOLING_ACTION['elements'] # nothing AUTO could set, nothing the app sees
    assert COOLING_LEAD_S == 60.0
